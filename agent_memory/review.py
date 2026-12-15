"""Trial-week review report: `python -m agent_memory.review --since YYYY-MM-DD` prints Markdown."""
from __future__ import annotations

import argparse
import json
import subprocess
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from agent_memory.config import load_config
import yaml

from agent_memory.okf import INACTIVE_STATUS, parse_front
from agent_memory.notes import load_notes

STAGES = ("harvest", "extract", "merge", "daily")


def _local_day(ts: str) -> date | None:
    """Local time zone calendar day of an ISO timestamp, or None if unparseable."""
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt.astimezone() if dt.tzinfo else dt).date()


def _read_jsonl(path: Path, since: date) -> list[dict]:
    rows: list[dict] = []
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return rows
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        d = _local_day(r.get("ts", ""))
        if d is not None and d >= since:
            r["_day"] = d
            rows.append(r)
    return rows


def _clean(s: object) -> str:
    return " ".join(str(s).replace("|", "/").split())


def _bullets(items: list[str], empty: str = "none") -> list[str]:
    return [f"- {i}" for i in items] if items else [f"- {empty}"]


def _git_changes(root: Path, since: date) -> tuple[list[str], list[str], str | None]:
    """Gold notes added and superseded since the date, from git history; failure yields an error note."""
    try:
        p = subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=off", "log", f"--since={since.isoformat()} 00:00", "--name-status",
                            "--format=", "--", "gold"], capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return [], [], "git history unavailable"
    added: list[str] = []
    touched: list[str] = []
    for ln in p.stdout.splitlines():
        parts = ln.split("\t")
        if len(parts) < 2 or not parts[1].startswith("gold/"):
            continue
        rel = parts[-1][len("gold/"):]
        if parts[0].startswith("A") and rel not in added:
            added.append(rel)
        if rel not in touched:
            touched.append(rel)
    superseded = []
    for rel in touched:
        try:
            if str(parse_front((root / "gold" / rel).read_text()).get("status", "")).lower() in INACTIVE_STATUS:
                superseded.append(rel)
        except (OSError, ValueError, yaml.YAMLError):
            continue
    return sorted(added), sorted(superseded), None


BRONZE_GROUPS = {"claude": "claude", "pi": "pi, copilot, opencode vs unknown",
                 "copilot": "pi, copilot, opencode vs unknown", "opencode": "pi, copilot, opencode vs unknown"}


def _bronze_session_days(root: Path, since: date) -> dict[str, set[date]] | None:
    """Local start days of counted sessions per comparison group, as a list per session.

    Returns None when there is no bronze data; raises on query errors. Sessions with any batch row
    are excluded and sidechain rows are ignored, as in agent_memory/extract.py.
    """
    bronze = root / "bronze"
    if not bronze.is_dir() or not any(bronze.rglob("*.parquet")):
        return None
    import duckdb
    rows = duckdb.sql(
        "SELECT harness, session_id, min(started_at) FILTER (WHERE NOT starts_with(role, 'sidechain:')), "
        f"bool_or(batch) FROM read_parquet('{bronze.as_posix()}/**/*.parquet', union_by_name=true) "
        "GROUP BY harness, session_id").fetchall()
    out: dict[str, list[date]] = defaultdict(list)
    for h, _sid, started, batch in rows:
        group = BRONZE_GROUPS.get(h)
        d = _local_day(started) if started else None
        if group and not batch and d is not None and d >= since:
            out[group].append(d)
    return out


def summarise(since: date, root: Path, today: date | None = None) -> str:
    root = Path(root)
    state = root / ".state"
    today = today or date.today()
    runs = _read_jsonl(state / "runs.jsonl", since)
    usage = _read_jsonl(state / "usage.jsonl", since)
    rejected = _read_jsonl(state / "merge-rejected.jsonl", since)
    out = [f"# Memory trial review: {since.isoformat()} to {today.isoformat()}", ""]

    out += ["## Runs by status", ""]
    for stage in STAGES:
        c = Counter(_clean(r.get("status") or "?") for r in runs if r.get("stage") == stage)
        out.append(f"- {stage}: " + (", ".join(f"{s} {n}" for s, n in sorted(c.items())) if c else "no runs"))
    out.append("")

    daily_days = {r["_day"] for r in runs if r.get("stage") == "daily"}
    out += ["## Days with no daily run", ""]
    if not daily_days:
        out.append("- no daily run recorded yet")
    else:
        first = min(daily_days)
        if any(r["_day"] < first for r in runs):
            out.append(f"- before first daily run: {first.isoformat()}")
        start, yesterday = max(since, first), today - timedelta(1)
        gaps = [(start + timedelta(i)).isoformat() for i in range((yesterday - start).days + 1)
                if (start + timedelta(i)) not in daily_days]
        out += _bullets(gaps, "no completed days to check yet" if start > yesterday else f"none, a daily row exists for every day from {start.isoformat()} to {yesterday.isoformat()}")
    if today not in daily_days:
        out.append("- today: daily run pending")
    out.append("")

    errors = [f"{_clean(r.get('stage') or '(none)')} / {_clean(r.get('harness') or 'unknown')}: "
              f"{_clean(r.get('error') or '(none)')} ({r['_day']})"
              for r in runs if r.get("status") == "error"]
    out += ["## Errors", ""] + _bullets(errors) + [""]

    added, superseded, git_err = _git_changes(root, since)
    out += ["## Notes added", ""] + _bullets([_clean(x) for x in added], git_err or "none") + [""]
    out += ["## Notes superseded", ""] + _bullets([_clean(x) for x in superseded], git_err or "none") + [""]

    prefixes = Counter(_clean(r.get("reason", "")).split(":")[0][:40] or "(no reason)" for r in rejected)
    out += ["## Rejected candidates", "", f"- total rejected: {len(rejected)}"]
    out += [f"- {p}: {n}" for p, n in prefixes.most_common(5)] + [""]

    recalls, pushes, shows = Counter(), Counter(), Counter()
    note_r: Counter = Counter()
    note_p: Counter = Counter()
    note_s: Counter = Counter()
    for u in usage:
        h = _clean(u.get("harness") or "unknown")
        cmd = u.get("cmd") or ("context" if u.get("query") is None else "recall")  # old records have no cmd
        if cmd == "show":
            shows[h] += 1
            if u.get("path"):
                note_s[_clean(u["path"])] += 1
            continue
        push = cmd == "context"
        (pushes if push else recalls)[h] += 1
        for n in u.get("notes") or []:
            (note_p if push else note_r)[_clean(n)] += 1
    out += ["## Recalls and pushes per harness", ""]
    harnesses = sorted(set(recalls) | set(pushes) | set(shows))
    out += _bullets([f"{h}: {recalls[h]} recalls, {pushes[h]} pushes, {shows[h]} shows" for h in harnesses],
                    "no usage logged")
    out += ["- Only Claude sets its harness name automatically; pi and Copilot log as unknown, "
            "so unknown rows may belong to either.", ""]
    out += ["## Returns per note", ""]
    out += _bullets([f"{n}: {note_r[n]} recalls, {note_p[n]} pushes, {note_s[n]} shows"
                     for n in sorted(set(note_r) | set(note_p) | set(note_s),
                                     key=lambda n: (-(note_r[n] + note_p[n] + note_s[n]), n))],
                    "no notes returned") + [""]

    notes = load_notes(root / "gold", personal=True)
    rels = [_clean(n.rel) for n in notes]
    out += ["## Notes never returned", ""]
    out += _bullets([r for r in rels if not note_r[r] and not note_p[r]], "none, or no active notes") + [""]
    out += ["## Notes pushed but never recalled", ""]
    out += _bullets([r for r in rels if note_p[r] and not note_r[r]], "none") + [""]
    out += ["## Notes with no applies_to or triggers", ""]
    out += _bullets([_clean(n.rel) for n in notes if not n.values("applies_to") and not n.values("triggers")],
                    "none, or no active notes") + [""]

    out += ["## Sessions with a recall (approximation)", ""]
    try:
        sess = _bronze_session_days(root, since)
    except Exception as e:
        out.append(f"- bronze query failed: {_clean(e)}")
    else:
        if sess is None:
            out.append("- no bronze data")
        else:
            udays: dict[str, set[date]] = defaultdict(set)
            for u in usage:
                h = _clean(u.get("harness") or "unknown")
                udays["claude" if h == "claude" else "pi, copilot, opencode vs unknown"].add(u["_day"])
            for g in sorted(sess):
                sdays = set(sess[g])
                out.append(f"- {g}: {len(sess[g])} sessions, {len(sdays)} days with sessions, "
                           f"{len(sdays - udays[g])} days with sessions but no recall or push")
            out += ["- Pi, Copilot and opencode usage is logged under unknown, so claude is compared with claude "
                    "usage and the other three combined with unknown usage.",
                    "- Approximation only: usage rows carry no session id, so this counts days, not sessions."]
    out += ["", "## Questions for review day", "",
            "- Keep: did recalled notes visibly help, and do we keep the system as is?",
            "- Tune triggers and caps: which notes were never returned or returned too often?",
            "- Extend backfill beyond 60 days: were useful older facts missing?",
            "- Stop: was the noise or the cost higher than the value?", ""]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(prog="agent_memory.review")
    ap.add_argument("--since", required=True, type=date.fromisoformat, help="YYYY-MM-DD go-live date")
    args = ap.parse_args()
    print(summarise(args.since, load_config().root))


if __name__ == "__main__":
    main()
