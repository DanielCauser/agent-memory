# agent-memory

A shared, cross-project memory for AI coding agents.

agent-memory reads your past sessions from several agent tools (Claude Code, pi, GitHub Copilot CLI, opencode). It finds the lasting lessons in them: corrections you gave, preferences you stated, facts about your environment, and the state of active projects. It keeps these lessons as a small, curated folder of Markdown notes. Agents read the notes back through the `pkm` CLI. A rule you teach one agent in one repo then applies in every repo and every tool.

## Why this project exists

Each agent tool has its own memory, and that memory usually stays inside one project. So you give the same correction again and again: "never force-push to main", "use UTC in logs", "put build output in /tmp". Each new session, repo or tool starts from zero.

agent-memory collects those lessons once, keeps only the ones that apply outside the project they came from, and makes them available to every agent. It runs on your own machine. Your sessions and notes stay on it, except the candidate lessons sent to the merge model (see [Privacy](#privacy)).

## How it works

The pipeline uses a bronze / silver / gold layout. It is designed to run once a day.

```mermaid
flowchart LR
    H["Agent session stores<br/>Claude Code, pi, Copilot CLI, opencode"] -->|harvest| B["bronze/<br/>Parquet, raw messages"]
    B -->|"extract (local model)"| S["silver/<br/>JSONL candidates"]
    S -->|"merge (Claude + rubric)"| G["gold/<br/>curated Markdown notes"]
    R["Plan registry (optional)"] -->|projects| G
    G -->|"pkm recall / pkm context"| A["Agents in any repo"]
```

| Stage | Module | What it does |
|---|---|---|
| harvest | `tools/harvest.py`, `tools/readers/` | Reads new messages from each tool's session store, read-only, into Parquet under `bronze/`. A cursor per tool tracks progress. |
| extract | `tools/extract.py`, `tools/prefilter.py` | Sends each session, in chunks, to a local model. The model returns candidate lessons with evidence. Candidates go to `silver/<date>.jsonl`. |
| projects | `tools/projects.py` | Optional. Writes one note per active plan from a JSON plan registry to `gold/projects/`. |
| merge | `tools/merge.py` | Sends new candidates to Claude with `curation-rubric.md`. Claude edits or creates notes in `gold/`. The script validates every change and commits it to git. If validation fails, it resets `gold/` and commits nothing. |
| summary | `tools/daily_summary.py` | Appends one status row per run to `.state/runs.jsonl`. |

### Design rules

- **The script decides, the model advises, files remember.** Each stage is resumable and idempotent. Models never choose scope, never see `.state/`, and never write outside `gold/`.
- **Secrets never reach a note.** `tools/secret_scan.py` checks every claim, snippet and note. A hit drops the item and logs only the rule name. You can add your own exact strings to `.state/denylist.txt`.
- **The vault stays small.** The rubric keeps only lessons that apply outside the project they came from. It rejects bug details, ticket status and other project-only facts, and logs a reason for each rejection.
- **Instruction files are never edited automatically.** Rules that belong in `CLAUDE.md` or `AGENTS.md` go to `.state/promote-proposal.md` for you to review.
- **The pipeline does not learn from itself.** Model calls run with `PKM_BATCH=1`. Harvest marks those sessions and extract skips them.

## The gold vault

`gold/` is the output that matters. It is an Obsidian-compatible folder of Markdown notes with YAML properties. This repo ships it empty.

| Folder | Contents |
|---|---|
| `gold/corrections/` | Times you corrected or pushed back on an agent. |
| `gold/preferences/` | Stated habits and working style. |
| `gold/info/` | Lasting facts about your tools and environment. |
| `gold/projects/` | Notes for active projects. |
| `gold/_dashboards/` | An Obsidian Bases view of the vault. |

Each note holds the rule, why it exists, and how to apply it. The properties `applies_to` (topic tags) and `triggers` (phrases) drive read-back. See `curation-rubric.md` for the full note format.

Example note, `gold/corrections/no-force-push.md`:

```markdown
---
slug: no-force-push
category: correction
scope: work
status: active
updated: 2026-01-15
sources: [c-1a2b3c]
applies_to: [git, github]
triggers: ["force push", "rewrite history"]
---
# Do not force-push to main

Do not force-push to main; open a pull request.

**Why:** a force-push removed a teammate's commits.
**How to apply:** on a shared branch, add a new commit or a revert.
```

## Read-back: the `pkm` CLI

Agents use two commands:

```bash
pkm recall "database migrations"     # ranked text search over the notes
pkm recall "my projects" --personal  # also include personal-scope notes
pkm context --cwd . --hook           # notes that match the current repo, as SessionStart hook JSON
```

- `recall` scores notes on triggers, tags, title and body, and returns the top 5. Recency breaks ties.
- `context` matches the repo name, git toplevel and parent folders against `applies_to`.

## Setup

### Requirements

- macOS or Linux, Python 3.11 or later, git.
- For extract: a CLI that runs a local model and prints its reply. The default config uses [pi](https://pi.dev) with [LM Studio](https://lmstudio.ai). A model with a 32k-token context works well.
- For merge: the [Claude Code](https://claude.com/claude-code) CLI (`claude`), logged in.

You can use other CLIs. Set `extract_cmd` and `merge_cmd` in `config.toml`. Extract passes the prompt after `--`. Merge passes the prompt on stdin.

### 1. Install

```bash
git clone https://github.com/<you>/agent-memory.git
cd agent-memory
python3 -m venv .venv
.venv/bin/pip install duckdb pyyaml pytest
.venv/bin/python -m pytest -q
ln -s "$PWD/bin/pkm" ~/.local/bin/pkm
```

### 2. Keep your vault private

Your notes are personal data. Before your first run, choose one option:

- **Option A (recommended):** delete the cloned `.git` folder and run `git init`. Then push only to a **private** remote, or keep the repo local.
- **Option B:** keep a public fork for code changes, and run the pipeline from a separate private clone.

Merge commits notes to the git repo at the data root, so the data root must be a git repo.

`bronze/`, `silver/` and `.state/` are in `.gitignore`. They hold raw session text and never go into git.

### 3. Configure

Edit `config.toml`. Every key has a comment. The main ones:

- `extract_cmd` and `merge_cmd`: the model CLIs.
- `max_chars`: the chunk size for extract. Keep it at about 40% of the local model's context window, in characters.
- `[scope_map]`: folder prefixes that are `personal`. Notes from those folders are hidden unless you pass `--personal`.
- `projects_registry`: an optional JSON plan file (format in `tools/projects.py`).

Environment variables:

| Variable | Purpose |
|---|---|
| `PKM_ROOT` | The data root (default: the repo folder). |
| `PKM_MODEL_HEALTH_URL` | The URL extract checks when the model returns nothing (default: LM Studio, `http://localhost:1234/v1/models`). If it does not answer, extract records `skipped` and the run continues. |
| `PKM_REGISTRY` | Overrides `projects_registry`. |
| `PKM_EXTRA_PATH` | Extra PATH entries for the daily script (scheduled jobs get a minimal PATH). |
| `PKM_HARNESS` | The tool name to log in recall usage. |

### 4. Run the pipeline

Run it once by hand:

```bash
tools/daily.sh
tail -n 1 .state/runs.jsonl
```

The first run harvests the last `backfill_days` of sessions. Extract can take a long time on the first run. A killed run resumes where it stopped.

### 5. Schedule it

macOS (launchd):

```bash
sed "s#__REPO__#$PWD#g" tools/launchd/com.example.pkm.daily.plist > ~/Library/LaunchAgents/com.example.pkm.daily.plist
launchctl load ~/Library/LaunchAgents/com.example.pkm.daily.plist
```

The template runs at 07:30. Change `StartCalendarInterval` to suit you.

Linux (cron):

```cron
30 7 * * * /path/to/agent-memory/tools/daily.sh
```

### 6. Tell your agents to use it

Add `tools/instruction-stub.md` to each tool's global instructions (for example `~/.claude/CLAUDE.md` or `AGENTS.md`). It tells agents to run `pkm recall` before they start work.

To push matching notes into every new Claude Code session, add a SessionStart hook to `~/.claude/settings.json`:

```json
{
  "hooks": {
    "SessionStart": [
      { "hooks": [ { "type": "command", "command": "pkm context --cwd \"$PWD\" --hook" } ] }
    ]
  }
}
```

## Quality checks

| Command | Purpose |
|---|---|
| `python -m tools.eval_recall` | Scores `pkm recall` on labelled cases in `eval/recall_cases.toml` (hit@k, recall@k, precision@k, MRR). Copy `eval/recall_cases.example.toml` and write cases for your own vault. |
| `python -m tools.scorecard fixtures` | Runs the real extract model on the session fixtures in `tests/fixtures/sessions/`. Reports found, missed and invented candidates. Use it to compare local models. |
| `python -m tools.review --since YYYY-MM-DD` | Prints a Markdown report of pipeline runs, candidates, merges and recall usage. |

## Privacy

- Harvest only reads the session stores. It never changes them.
- Raw sessions (`bronze/`) and candidates (`silver/`) stay on your machine and out of git.
- Extract uses a local model, so full transcripts stay on your machine.
- Merge sends candidate lessons and short evidence snippets (300 characters at most, secret-scanned) to Claude.
- Merge removes `ANTHROPIC_API_KEY` from its environment, so `claude` uses your logged-in account.

## Limits

- The readers depend on each tool's on-disk session format. If a tool changes its format, that reader may need an update. Readers skip lines they cannot parse.
- The opencode reader copies the database to a temp folder before it reads it.
- Tested on macOS. Linux should work. Windows is not supported.

## Repository layout

| Path | Contents |
|---|---|
| `bin/pkm` | CLI wrapper. |
| `config.toml` | Pipeline settings. |
| `curation-rubric.md` | Rules the merge model follows. |
| `eval/` | Example recall cases. |
| `gold/` | The vault (empty in this repo). |
| `tools/` | Pipeline stages, readers, CLI, prompts and the launchd template. |
| `tests/` | pytest suite and synthetic fixtures. |

## Licence

MIT. See `LICENSE`.
