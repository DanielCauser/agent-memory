"""Silver candidates -> gold notes (Sonnet through `merge_cmd`, curated by curation-rubric.md).

The shell decides, the model advises, files remember:
- Candidates not yet in cursor `merge.processed` (and, with `since`, created on/after that date) are
  merged in batches of BATCH. No new candidates means no model call.
- The model gets the rubric, the existing gold index and ONLY claims plus <=300-char evidence snippets
  (never transcripts). It runs with cwd=gold/ and may write notes there; it reports rejections and
  lasting-rule candidates as `REJECT:` / `PROMOTE:` lines, which THIS script writes to
  `.state/merge-rejected.jsonl` and `.state/promote-proposal.md` (the model never sees `.state/`).
- Afterwards every changed gold file is validated (YAML, required properties, filename == slug,
  category matches folder, no secret hits, project notes keep their generated head). Anything wrong, or
  any write outside gold/, aborts: gold is reset to HEAD, nothing is committed, the error is reported.
- gold/ must be clean (committed) before a run so a reset can never destroy hand edits.
- Commit message: `docs(memory): ...`. API key is unset and PKM_BATCH=1 so harvest flags the session.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from dataclasses import asdict
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

from agent_memory.config import load_config
from agent_memory.resources import data_text
from agent_memory.cursor import Cursor
from agent_memory.harvest import RunRow
from agent_memory.projects import MARKER
from agent_memory.secret_scan import scan

BATCH = 20
TIMEOUT = 1500
SNIPPET_MAX = 300
REQUIRED = ("category", "scope", "status", "updated", "sources", "applies_to")
FOLDER_CATEGORY = {"corrections": "correction", "preferences": "preference", "info": "info"}
STATUSES = {"active", "superseded"}
SLUG_RX = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SKIP_DIRS = {".git", ".venv", "bronze", "silver", "archive", ".state", "__pycache__", ".pytest_cache", "gold"}


class Abort(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git(root: Path, *args: str, check: bool = True) -> str:
    cmd = ["git", "-C", str(root)]
    if not subprocess.run(cmd + ["config", "user.email"], capture_output=True, text=True).stdout.strip():
        cmd += ["-c", "user.name=pkm", "-c", "user.email=pkm@localhost"]
    p = subprocess.run(cmd + list(args), capture_output=True, text=True, check=check)
    return p.stdout


def _snapshot(root: Path) -> dict[str, str]:
    snap: dict[str, str] = {}
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            p = Path(dirpath) / f
            try:
                if p.stat().st_size < 5_000_000:
                    snap[str(p.relative_to(root))] = hashlib.sha1(p.read_bytes()).hexdigest()
            except OSError:
                pass
    return snap


def _candidates(root: Path, since: date | None) -> list[dict]:
    done = set(Cursor(root).get("merge").get("processed", []))
    out: list[dict] = []
    for f in sorted((root / "silver").glob("*.jsonl")):
        for line in f.read_text().splitlines():
            if not line.strip():
                continue
            try:
                c = json.loads(line)
            except json.JSONDecodeError:
                continue
            if c.get("id") in done:
                continue
            if since and str(c.get("created", ""))[:10] < since.isoformat():
                continue
            out.append(c)
    order = {"correction": 0, "preference": 1, "info": 2, "project": 3}
    out.sort(key=lambda c: (order.get(c.get("category"), 9), c.get("created", "")))
    return out


def _front(text: str) -> dict:
    m = re.match(r"---\n(.*?)\n---\n?", text, re.S)
    if not m:
        raise ValueError("no front matter")
    data = yaml.safe_load(m.group(1))
    if not isinstance(data, dict):
        raise ValueError("front matter is not a mapping")
    return data


def _index(gold: Path) -> str:
    lines = []
    for p in sorted(gold.glob("*/*.md")):
        if p.parent.name not in FOLDER_CATEGORY:
            continue
        try:
            fm = _front(p.read_text())
        except Exception:  # noqa: BLE001
            fm = {}
        title = next((ln[2:] for ln in p.read_text().splitlines() if ln.startswith("# ")), p.stem)
        lines.append(f"- {p.relative_to(gold)} | status={fm.get('status')} | applies_to={fm.get('applies_to')} | {title}")
    projects = [f"- projects/{p.name} (active project note; you may only add prose below its {MARKER} line)"
                for p in sorted((gold / "projects").glob("*.md"))] if (gold / "projects").exists() else []
    return "\n".join(lines) or "(no notes yet)", "\n".join(projects) or "(none)"


def _prompt(root: Path, batch: list[dict]) -> str:
    rubric = data_text("curation-rubric.md")
    idx, projects = _index(root / "gold")
    slim = [{"id": c["id"], "category": c.get("category"), "scope": c.get("scope"), "project": c.get("project"),
             "confidence": c.get("confidence"), "claim": c.get("claim"),
             "snippet": str((c.get("evidence") or {}).get("snippet", ""))[:SNIPPET_MAX]} for c in batch]
    return (data_text("prompts/merge.md").replace("{{rubric}}", rubric).replace("{{index}}", idx)
            .replace("{{projects}}", projects).replace("{{today}}", date.today().isoformat())
            .replace("{{candidates}}", "\n".join(json.dumps(s) for s in slim)))


def _run_model(cfg, root: Path, prompt: str) -> str:
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    env["PKM_BATCH"] = "1"
    cmd = shlex.split(cfg.merge_cmd)
    if "claude" in Path(cmd[0]).name:
        cmd += ["--permission-mode", "acceptEdits", "--allowedTools", "Read", "Write", "Edit", "Glob", "Grep"]
    try:
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=TIMEOUT,
                           env=env, cwd=root / "gold")
    except subprocess.TimeoutExpired as e:
        raise Abort("merge session timed out") from e
    if p.returncode != 0:
        raise Abort(f"merge session failed rc={p.returncode}: {p.stderr[-300:]}")
    return p.stdout


def _parse_reply(raw: str) -> tuple[list[dict], list[dict]]:
    rejects, promotes = [], []
    for line in raw.splitlines():
        line = line.strip().lstrip("-*` ").strip()
        m = re.match(r"(REJECT|PROMOTE):\s*(\{.*\})\s*`*$", line)
        if not m:
            continue
        try:
            obj = json.loads(m.group(2))
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            (rejects if m.group(1) == "REJECT" else promotes).append(obj)
    return rejects, promotes


def _changed(root: Path) -> list[tuple[str, str]]:
    out = _git(root, "status", "--porcelain", "-z", "-uall", "--", "gold")
    res = []
    for ent in [e for e in out.split("\0") if e]:
        res.append((ent[:2].strip(), ent[3:]))
    return res


def _validate(root: Path, changes: list[tuple[str, str]], deny: list[str]) -> list[str]:
    errs: list[str] = []
    for code, rel in changes:
        path = root / rel
        if "D" in code and not path.exists():
            continue
        parts = Path(rel).parts  # gold, folder, ...
        folder = parts[1] if len(parts) > 2 else ""
        text = path.read_text(errors="replace")
        hits = scan(text, deny)
        if hits:
            errs.append(f"{rel}: secret hit ({', '.join(hits)})")
            continue
        if parts[1:2] == ("_dashboards",):
            continue
        if not rel.endswith(".md"):
            if path.name != ".gitkeep":
                errs.append(f"{rel}: unexpected file type")
            continue
        if folder == "projects":
            if len(parts) != 3 or code == "??":
                errs.append(f"{rel}: project notes are created only by projects.py")
                continue
            old = _git(root, "show", f"HEAD:{rel}", check=False)
            if MARKER not in text or old.split(MARKER)[0] != text.split(MARKER)[0]:
                errs.append(f"{rel}: project note head/marker was changed")
            continue
        if folder not in FOLDER_CATEGORY or len(parts) != 3:
            errs.append(f"{rel}: notes must be gold/<corrections|preferences|info>/<slug>.md")
            continue
        try:
            fm = _front(text)
        except Exception as e:  # noqa: BLE001
            errs.append(f"{rel}: invalid YAML ({str(e).splitlines()[0]})")
            continue
        miss = [k for k in REQUIRED if fm.get(k) in (None, "", [])]
        if miss:
            errs.append(f"{rel}: missing {', '.join(miss)}")
        slug = path.stem
        if not SLUG_RX.match(slug) or ("slug" in fm and fm["slug"] != slug):
            errs.append(f"{rel}: filename must equal slug (lowercase kebab-case)")
        if fm.get("category") != FOLDER_CATEGORY[folder]:
            errs.append(f"{rel}: category {fm.get('category')!r} does not match folder {folder}")
        if fm.get("status") not in STATUSES:
            errs.append(f"{rel}: status must be one of {sorted(STATUSES)}")
        if fm.get("scope") not in ("work", "personal"):
            errs.append(f"{rel}: scope must be work or personal")
        if not isinstance(fm.get("updated"), (date, str)) or not re.match(r"\d{4}-\d{2}-\d{2}", str(fm.get("updated"))):
            errs.append(f"{rel}: updated must be YYYY-MM-DD")
        for k in ("sources", "applies_to", "triggers"):
            if not isinstance(fm.get(k), list) or not fm.get(k):
                errs.append(f"{rel}: {k} must be a non-empty list")
    return errs


def _reset_gold(root: Path) -> None:
    _git(root, "checkout", "-q", "--", "gold", check=False)
    _git(root, "clean", "-fdq", "--", "gold", check=False)


def _append_jsonl(path: Path, objs: list[dict]) -> None:
    if objs:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as fh:
            for o in objs:
                fh.write(json.dumps(o) + "\n")


def merge(root: Path, since: date | None = None) -> RunRow:
    root = Path(root)
    cfg = load_config(root)
    state = root / ".state"
    state.mkdir(parents=True, exist_ok=True)
    started = _now()
    deny_file = state / "denylist.txt"
    deny = deny_file.read_text().splitlines() if deny_file.exists() else []

    def finish(status: str, n_cands: int, n_notes: int, error: str | None = None) -> RunRow:
        row = RunRow(started, "merge", "all", status, n_cands, n_notes, error)
        _append_jsonl(state / "runs.jsonl", [asdict(row)])
        return row

    cands = _candidates(root, since)
    if not cands:
        return finish("ok", 0, 0)
    if _changed(root):
        return finish("error", 0, 0, "gold/ has uncommitted changes; commit or discard them first")

    cursor = Cursor(root)
    total_notes = total_cands = 0
    batches = [cands[i:i + BATCH] for i in range(0, len(cands), BATCH)]
    carried = 0
    if cfg.max_merge_batches > 0 and len(batches) > cfg.max_merge_batches:
        carried = sum(len(b) for b in batches[cfg.max_merge_batches:])
        batches = batches[:cfg.max_merge_batches]
    note = f"{carried} candidates carried to next run" if carried else None
    for n, batch in enumerate(batches, 1):
        before = _snapshot(root)
        try:
            raw = _run_model(cfg, root, _prompt(root, batch))
            after = _snapshot(root)
            outside = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
            if outside:
                for k in outside:
                    if k not in before:
                        (root / k).unlink(missing_ok=True)
                    else:
                        _git(root, "checkout", "-q", "--", k, check=False)
                raise Abort("merge session wrote outside gold/: " + ", ".join(outside[:5]))
            changes = _changed(root)
            errs = _validate(root, changes, deny)
            if errs:
                raise Abort("invalid gold changes: " + "; ".join(errs))
        except Abort as e:
            _reset_gold(root)
            return finish("error", total_cands, total_notes, f"batch {n}/{len(batches)} aborted, nothing committed: {e}")

        by_id = {c["id"]: c for c in batch}
        rejects, promotes = _parse_reply(raw)
        _append_jsonl(state / "merge-rejected.jsonl", [
            {"ts": _now(), "id": r.get("id"), "reason": str(r.get("reason") or "no reason given"),
             "category": by_id.get(r.get("id"), {}).get("category"),
             "claim": str(by_id.get(r.get("id"), {}).get("claim", ""))[:300]} for r in rejects])
        prop = [p for p in promotes if not scan(json.dumps(p), deny)]
        if prop:
            with open(state / "promote-proposal.md", "a") as fh:
                for p in prop:
                    fh.write(f"- {p.get('rule')}\n  - why: {p.get('why', '')}\n  - from: {p.get('ids', [])}\n")
        notes = [rel for code, rel in changes if rel.endswith(".md") and (root / rel).exists()]
        if changes:
            _git(root, "add", "-A", "--", "gold")
            kept = len(by_id) - len(rejects)
            _git(root, "commit", "-q", "-m",
                 f"docs(memory): merge {len(by_id)} candidates ({kept} kept, {len(rejects)} rejected), "
                 f"{len(notes)} notes changed [batch {n}/{len(batches)}]")
        total_notes += len(notes)
        total_cands += len(by_id)
        cur = cursor.get("merge")
        cursor.set("merge", {"processed": sorted(set(cur.get("processed", [])) | set(by_id))})
    return finish("ok", total_cands, total_notes, note)


def main() -> int:
    since = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else None
    row = merge(load_config().root, since)
    print(f"merge {row.status}: candidates={row.sessions} notes={row.messages} {row.error or ''}")
    return 0 if row.status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
