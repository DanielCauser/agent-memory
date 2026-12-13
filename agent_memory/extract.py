"""Bronze -> silver extraction loop (local model through `extract_cmd`).

Design: the shell (this module) decides, the model advises, files remember.
- Queue: `.state/extract-status.md`, one checklist line per session; the first unchecked line is
  taken, ONE session handled in a fresh model context per chunk, the line rewritten, repeat.
  A killed run resumes. A session that killed the loop twice (`.state/extract-attempts.json`) is
  parked (cursor key `extract.parked`) and never re-queued.
- Model reply is forced: `CANDIDATE: {json}` lines then a final `VERDICT: CANDIDATES|NONE`. The
  last VERDICT line wins; a missing one is `unparseable` and yields no candidate.
- Scope comes from config `scope_map` (longest project_dir prefix) or `default_scope`, never the model.
- Every claim/snippet/project is secret-scanned; hits are dropped and only the rule name is logged
  to `.state/secret-drops.jsonl`.
- Sessions with any `batch=true` row, and sidechain (subagent) rows, are never extracted.
- Sessions with fewer than `min_user_messages` user rows are skipped (not marked done, so re-evaluated
  each run); pending sessions are queued newest first.
- Model server down -> a `skipped` run row and no cursor change.
- Progress cursor per session = highest seq extracted, so a resumed session only re-reads its tail.
- Model replies are launched with PKM_BATCH=1 and the prompt starts with a `PKM_BATCH` line, so
  the harvest flags any pi/claude session this creates.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
import urllib.request
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import duckdb

from agent_memory.config import Config, load_config
from agent_memory.cursor import Cursor
from agent_memory.harvest import RunRow
from agent_memory.prefilter import chunks, session_text
from agent_memory.resources import data_text
from agent_memory.secret_scan import scan

CATEGORIES = {"correction", "preference", "project", "info"}
SNIPPET_MAX = 300
CHUNK_TIMEOUT = 900
class LMDown(Exception):
    pass


class ExtractError(Exception):
    """The extract command failed (not found, non-zero exit, or no output). The session is retried."""


def model_up(url: str) -> bool:
    """True if the model server answers. An empty URL means no health check."""
    if not url:
        return True
    try:
        urllib.request.urlopen(url, timeout=3).read(1)
        return True
    except Exception:  # noqa: BLE001
        return False


def parse_reply(raw: str) -> tuple[str, list[dict]]:
    """Return ("ok", candidates) or ("unparseable", [])."""
    verdict = None
    cands: list[dict] = []
    for line in raw.splitlines():
        line = line.strip().lstrip("-*` ").strip()
        m = re.match(r"VERDICT:\s*(CANDIDATES|NONE)\b", line)
        if m:
            verdict = m.group(1)
            continue
        m = re.match(r"CANDIDATE:\s*(\{.*\})\s*`*$", line)
        if m:
            try:
                obj = json.loads(m.group(1))
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                cands.append(obj)
    if verdict is None:
        return "unparseable", []
    return "ok", ([] if verdict == "NONE" else cands)


CUE_RX = re.compile(
    r"\b(always|never|don'?t|do not|stop|i told you|again|missing|should|must|instead|no,|no no|from now on|"
    r"going forward|i want|i prefer|i'd like|ever|not what i|wrong|please make sure)\b", re.I)
CUE_MAX_LINES = 10
CUE_LINE_MAX = 400


def cue_lines(chunk: str) -> str:
    """Deterministic aid: the user's own messages with rule-like wording, shown to the model up front."""
    out = []
    for line in chunk.splitlines():
        if re.match(r"\[\d+\] user: ", line) and CUE_RX.search(line):
            out.append(line if len(line) <= CUE_LINE_MAX else line[:CUE_LINE_MAX] + "...")
        if len(out) >= CUE_MAX_LINES:
            break
    return "\n".join(out)


def scope_for(cfg: Config, project_dir: str) -> str:
    best = ""
    for prefix in cfg.scope_map:
        if project_dir == prefix or project_dir.startswith(prefix.rstrip("/") + "/"):
            if len(prefix) > len(best):
                best = prefix
    return cfg.scope_map[best] if best else cfg.default_scope


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ask(cfg: Config, prompt: str, lm_check: Callable[[], bool]) -> str:
    argv = shlex.split(cfg.extract_cmd)
    cmd = argv + ["--", prompt]
    env = {**os.environ, "PKM_BATCH": "1"}
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=CHUNK_TIMEOUT, env=env, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise ExtractError(f"extract command not found: {argv[0] if argv else ''}") from None
    except subprocess.TimeoutExpired:
        if not lm_check():
            raise LMDown() from None
        return ""
    out = p.stdout
    if p.returncode != 0 or not out.strip():
        if not lm_check():
            raise LMDown()
        tail = (p.stderr or "").strip()[-300:]
        why = f"exit code {p.returncode}" if p.returncode != 0 else "no output"
        raise ExtractError(f"extract command failed ({why}): {tail}".rstrip(": "))
    return out


def _load_sessions(root: Path, min_user_messages: int = 0) -> dict[str, list[dict]]:
    """Non-batch, non-sidechain sessions with >= min_user_messages user rows: key `harness:session_id` -> rows ordered by seq."""
    if not list((root / "bronze").glob("harness=*/month=*/*.parquet")):
        return {}
    con = duckdb.connect()
    cur = con.execute(
        "SELECT harness, session_id, project_dir, started_at, ts, seq, role, text, tool_name, batch "
        "FROM read_parquet(?, hive_partitioning=false) ORDER BY harness, session_id, seq",
        [str(root / "bronze" / "harness=*" / "month=*" / "*.parquet")],
    )
    cols = [d[0] for d in cur.description]
    sessions: dict[str, list[dict]] = {}
    batch: set[str] = set()
    for tup in cur.fetchall():
        r = dict(zip(cols, tup))
        key = f"{r['harness']}:{r['session_id']}"
        if r["batch"]:
            batch.add(key)
        if r["role"].startswith("sidechain:"):
            continue
        sessions.setdefault(key, []).append(r)
    for k in batch:
        sessions.pop(k, None)
    for k in [k for k, rows in sessions.items() if sum(r["role"] == "user" for r in rows) < min_user_messages]:
        del sessions[k]  # too short to be worth the model; not marked done, so re-evaluated each run
    return sessions


def _recency(rows: list[dict]) -> str:
    """Latest message ts of a session, falling back to started_at; "" when both are missing."""
    return max((r["ts"] or r["started_at"] or "" for r in rows), default="")


def _write_status(path: Path, header: list[str], lines: list[str]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(header + ["", "## Queue"] + lines) + "\n")
    tmp.replace(path)


def _build_candidate(cfg: Config, rows: list[dict], c: dict, chunk_lo: int, chunk_hi: int, drops: list[dict]) -> dict | None:
    category = c.get("category")
    claim = c.get("claim")
    if category not in CATEGORIES or not isinstance(claim, str) or not claim.strip():
        return None
    claim = claim.strip()
    snippet = str(c.get("snippet") or "")[:SNIPPET_MAX]
    project = c.get("project")
    project = str(project).strip() if isinstance(project, str) and project.strip() and project.strip().lower() != "null" else None
    deny_file = cfg.root / ".state" / "denylist.txt"
    deny = deny_file.read_text().splitlines() if deny_file.exists() else []
    sid = rows[0]["session_id"]
    for field_name, value in (("claim", claim), ("snippet", snippet), ("project", project or "")):
        for rule in scan(value, deny):
            drops.append({"ts": _now(), "session_id": sid, "field": field_name, "rule": rule})
        if scan(value, deny):
            return None

    def as_int(v, default):
        try:
            return int(v)
        except (TypeError, ValueError):
            return default

    lo = min(max(as_int(c.get("seq_from"), chunk_lo), chunk_lo), chunk_hi)
    hi = min(max(as_int(c.get("seq_to"), lo), lo), chunk_hi)
    try:
        conf = float(c.get("confidence", 0.5))
    except (TypeError, ValueError):
        conf = 0.5
    conf = round(min(max(conf, 0.0), 1.0), 2)
    ident = hashlib.sha256(f"{rows[0]['harness']}|{sid}|{category}|{claim}".encode()).hexdigest()[:16]
    return {
        "id": ident,
        "category": category,
        "claim": claim,
        "evidence": {"session_id": sid, "seq_from": lo, "seq_to": hi, "snippet": snippet},
        "project": project,
        "scope": scope_for(cfg, rows[0]["project_dir"] or ""),
        "confidence": conf,
        "harness": rows[0]["harness"],
        "created": _now(),
    }


def _existing_ids(root: Path) -> set[str]:
    ids: set[str] = set()
    for f in (root / "silver").glob("*.jsonl"):
        for line in f.read_text().splitlines():
            if line.strip():
                try:
                    ids.add(json.loads(line)["id"])
                except (json.JSONDecodeError, KeyError):
                    pass
    return ids


def _process(cfg: Config, rows: list[dict], lm_check: Callable[[], bool]) -> dict:
    template = data_text("prompts/extract.md")
    text = session_text(rows)
    seqs = [r["seq"] for r in rows]
    found: list[dict] = []
    drops: list[dict] = []
    unparseable = n_chunks = 0
    for ch in chunks(text, cfg.max_chars):
        n_chunks += 1
        marks = [int(m) for m in re.findall(r"^\[(\d+)\]", ch, re.M)]
        lo, hi = (min(marks), max(marks)) if marks else (min(seqs), max(seqs))
        prompt = (template.replace("{{session_id}}", rows[0]["session_id"])
                  .replace("{{project_dir}}", rows[0]["project_dir"] or "")
                  .replace("{{cues}}", cue_lines(ch) or "(none found)")
                  .replace("{{transcript}}", ch))
        status, cands = parse_reply(_ask(cfg, prompt, lm_check))
        if status == "unparseable":
            unparseable += 1
            continue
        for c in cands:
            built = _build_candidate(cfg, rows, c, lo, hi, drops)
            if built:
                found.append(built)
    return {"candidates": found, "drops": drops, "unparseable": unparseable, "chunks": n_chunks}


def _append_jsonl(path: Path, objs: list[dict]) -> None:
    if not objs:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as fh:
        for o in objs:
            fh.write(json.dumps(o) + "\n")


def extract(root: Path, lm_check: Callable[[], bool] | None = None) -> RunRow:
    root = Path(root)
    cfg = load_config(root)
    health_url = os.environ.get("PKM_MODEL_HEALTH_URL") or cfg.model_health_url
    lm_check = lm_check or (lambda: model_up(health_url))
    state = root / ".state"
    state.mkdir(parents=True, exist_ok=True)
    status_path = state / "extract-status.md"
    attempts_path = state / "extract-attempts.json"
    runs = state / "runs.jsonl"
    started = _now()
    die_after = int(os.environ.get("TEST_DIE_AFTER") or 0)

    def finish(status: str, sessions: int, messages: int, error: str | None = None) -> RunRow:
        row = RunRow(started, "extract", "all", status, sessions, messages, error)
        _append_jsonl(runs, [asdict(row)])
        return row

    if not lm_check():
        return finish("skipped", 0, 0)

    cursor = Cursor(root)
    cstate = cursor.get("extract")
    done: dict[str, int] = cstate.get("done", {})
    parked: list[str] = cstate.get("parked", [])
    sessions = _load_sessions(root, cfg.min_user_messages)

    if status_path.exists() and "status: IN PROGRESS" in status_path.read_text():
        pass  # resume
    else:
        lines = []
        # newest first (missing timestamp last, tiebreak harness then session_id) so a partial run covers recent history
        ordered = sorted(sessions.items(), key=lambda kv: (kv[1][0]["harness"], kv[1][0]["session_id"]))
        ordered.sort(key=lambda kv: (_recency(kv[1]) != "", _recency(kv[1])), reverse=True)
        for key, rows in ordered:
            if key in parked:
                continue
            max_seq = max(r["seq"] for r in rows)
            if max_seq > done.get(key, -1):
                lines.append(f"- [ ] {key} fp={max_seq}")
        if not lines:
            return finish("ok", 0, 0)
        attempts_path.write_text("{}")
        _write_status(status_path, ["# extract run", f"started: {started}", "status: IN PROGRESS"], lines)

    attempts: dict[str, int] = json.loads(attempts_path.read_text()) if attempts_path.exists() else {}
    n_sessions = n_messages = handled = 0
    try:
        while True:
            text = status_path.read_text().splitlines()
            idx = next((i for i, ln in enumerate(text) if ln.startswith("- [ ] ")), None)
            if idx is None:
                break
            m = re.match(r"- \[ \] (\S+) fp=(\d+)", text[idx])
            key, fp = m.group(1), int(m.group(2))

            def set_line(new: str) -> None:
                text[idx] = new
                tmp = status_path.with_suffix(".tmp")
                tmp.write_text("\n".join(text) + "\n")
                tmp.replace(status_path)

            att = attempts.get(key, 0)
            if att >= 2:  # killed or hung the loop twice: park it, keep going
                parked.append(key)
                cursor.set("extract", {"done": done, "parked": sorted(set(parked))})
                set_line(f"- [!] {key} parked after {att} attempts")
                continue
            attempts[key] = att + 1
            attempts_path.write_text(json.dumps(attempts))
            rows = [r for r in sessions.get(key, []) if r["seq"] > done.get(key, -1)]
            if not rows:
                set_line(f"- [x] {key} nothing new")
                continue
            t0 = time.time()
            res = _process(cfg, rows, lm_check)
            fresh = [c for c in res["candidates"] if c["id"] not in _existing_ids(root)]
            by_id = {c["id"]: c for c in fresh}
            day = datetime.now().strftime("%Y-%m-%d")  # local time zone
            _append_jsonl(root / "silver" / f"{day}.jsonl", list(by_id.values()))
            _append_jsonl(state / "secret-drops.jsonl", res["drops"])
            secs = time.time() - t0
            _append_jsonl(state / "extract-stats.jsonl", [{
                "ts": _now(), "key": key, "chunks": res["chunks"], "candidates": len(by_id),
                "secret_drops": len(res["drops"]), "unparseable": res["unparseable"], "seconds": round(secs, 1)}])
            done[key] = max(r["seq"] for r in rows)
            cursor.set("extract", {"done": done, "parked": sorted(set(parked))})
            set_line(f"- [x] {key} candidates={len(by_id)} unparseable={res['unparseable']} secret_drops={len(res['drops'])}")
            n_sessions += 1
            n_messages += len(rows)
            handled += 1
            if die_after and handled >= die_after:
                os.kill(os.getpid(), signal.SIGKILL)  # test hook: simulate a crash
    except LMDown:
        attempts[key] = max(attempts.get(key, 1) - 1, 0)  # not the session's fault
        attempts_path.write_text(json.dumps(attempts))
        return finish("skipped", n_sessions, n_messages, "model server went away mid-run")
    except ExtractError as e:
        attempts[key] = max(attempts.get(key, 1) - 1, 0)  # a broken command is not the session's fault
        attempts_path.write_text(json.dumps(attempts))
        return finish("error", n_sessions, n_messages, str(e))
    status_path.write_text(status_path.read_text().replace("status: IN PROGRESS", "status: COMPLETE"))
    return finish("ok", n_sessions, n_messages)


def main() -> int:
    row = extract(load_config().root)
    print(f"extract {row.status}: sessions={row.sessions} messages={row.messages} {row.error or ''}")
    return 0 if row.status in ("ok", "skipped") else 1


if __name__ == "__main__":
    sys.exit(main())
