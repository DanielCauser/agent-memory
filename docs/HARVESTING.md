# Harvesting guide

Harvesting turns your past agent sessions into notes. `pkm run` does all of it. This guide shows the stages, the state files, how to re-run one stage and how to fix common problems.

Paths below are relative to the vault root. The default vault root is `~/.agent-memory`.

## Stages

`pkm run` runs these stages in order. A failing stage stops the rest.

| Stage | Reads | Writes |
|---|---|---|
| harvest | Session files of each harness | `bronze/` and `.state/cursors.json` |
| extract | `bronze/` | `silver/<date>.jsonl` |
| projects | A JSON plan registry (optional) | `gold/projects/` |
| merge | `silver/` and `curation-rubric.md` | `gold/` and one git commit per batch |
| summary | Rows of this run in `runs.jsonl` | One `daily` row in `.state/runs.jsonl` |

- Harvest skips session files changed in the last `quiet_hours` hours (default 2). On the first run it reads only the last `backfill_days` days (default 60).
- Extract skips sessions with fewer than `min_user_messages` user messages (default 3). It also skips sessions that a pipeline run started.
- Merge sends 20 candidates per batch, with the rubric and an index of existing notes. The merge model can read `gold/`. It never sees transcripts.
- Merge handles 20 candidates per batch. It runs at most `max_merge_batches` batches per run (default 2). Other candidates wait for the next run.
- Projects does nothing unless `projects_registry` in `config.toml` (or `PKM_REGISTRY`) names a file.

## State files

All state is under `.state/`, except `bronze/` and `silver/`. None of it goes into git.

| Path | What it holds |
|---|---|
| `.state/runs.jsonl` | One JSON row per stage and per run. The last row with `"stage": "daily"` is the run result. |
| `.state/logs/` | `daily-<date>.log` for each `pkm run`. Also `launchd.log` (macOS) or `cron.log` (cron). |
| `.state/lock` | A folder that exists while a run is active. |
| `.state/cursors.json` | How far each harness, extract and merge have read. |
| `.state/extract-status.md` | The extract queue. One checklist line per session. |
| `.state/extract-attempts.json` | Attempt counts. A session that stopped the loop twice is parked. |
| `.state/extract-stats.jsonl` | Per-chunk extract statistics. |
| `.state/secret-drops.jsonl` | Rule names of dropped secret hits. It never holds the secret. |
| `.state/merge-rejected.jsonl` | Candidates that merge rejected, each with a reason. |
| `.state/promote-proposal.md` | Rules that may belong in `CLAUDE.md` or `AGENTS.md`. You review them. |
| `.state/denylist.txt` | Your own strings that must never reach a note. One per line. You create it. |
| `.state/usage.jsonl` | One row per `pkm recall` or `pkm context` call. |
| `silver/<date>.jsonl` | Candidate lessons from extract. |
| `bronze/` | Raw messages in Parquet files. |

## Read the result

Show the last run:

```bash
tail -n 1 ~/.agent-memory/.state/runs.jsonl
```

The `status` is one of:

- `ok`: the run finished.
- `noop`: no stage had input.
- `skipped`: another run holds the lock, or extract was skipped with nothing else to do.
- `error`: a stage failed. The `error` field says which.

Read the log of a run in `.state/logs/daily-<date>.log`. `pkm doctor` also checks the last run. It warns if the last run failed or is older than 48 hours.

## Re-run one stage

Each stage is a Python module. The stage modules read the vault from `PKM_ROOT`, not from `--root`. Set it first:

```bash
export PKM_ROOT=~/.agent-memory
python -m agent_memory.harvest
python -m agent_memory.extract
python -m agent_memory.projects
python -m agent_memory.merge
```

Use the Python that runs `pkm`. The first line of the `pkm` script names it (`head -1 "$(command -v pkm)"`). In a checkout, use `.venv/bin/python`.

`python -m agent_memory.merge` takes an optional date, `YYYY-MM-DD`. It then merges only candidates created on or after that date.

To run all stages, use `pkm run`. There is no `pkm` command for a single stage. Stages are resumable, so you can run them again safely.

A stage run by hand does not take the lock. Extract and merge set `PKM_BATCH=1` for every model call themselves. Their prompts also start with a `PKM_BATCH` line. Harvest uses that line to mark the sessions these calls create, and extract skips them. You do not need to export anything.

## The schedule on Linux

The systemd user timer does not run while you are logged out. To run it then, enable linger: `loginctl enable-linger $USER`. The timer sets `Persistent=true`. If the machine was off or you were logged out, the missed run starts at your next login.

## The lock

`pkm run` creates the folder `.state/lock` at the start and removes it at the end. If another run finds the lock, it records `skipped: lock held` and exits with code 1.

A lock older than 6 hours is stale. The next `pkm run` prints `stale lock (>6h), retaking` and takes it over. If a run was killed less than 6 hours ago, wait, or remove the folder yourself:

```bash
rm -r ~/.agent-memory/.state/lock
```

Do this only if no `pkm run` is active.

## Troubleshooting

### Extract is `skipped` because the model server is down

If `model_health_url` in `[extract]` is set (or `PKM_MODEL_HEALTH_URL`), extract checks the URL before any model call, and again when the model returns nothing. If the URL does not answer, extract records `skipped` and changes no cursor. The run is not a failure. Start the model server. The next run picks up the same sessions. If you do not use a local server, leave `model_health_url` empty.

### The guard fails

`pkm run`, merge, `pkm init` and `pkm schedule install` print the guard problem. Each message starts with a code:

- `inside-package`: the vault is inside the installed code. Choose another path.
- `inside-checkout`: the vault is inside an agent-memory checkout, or holds a `pyproject.toml` named agent-memory. Move the vault, or remove `pyproject.toml` and the other code files (see "Upgrading from a pre-release vault" in the README).
- `upstream-remote`: a vault remote points at the agent-memory repo. Remove that remote with `git remote remove`.
- `public-remote`: a vault remote is on a public host. Use a private remote, then list its exact URL in `allowed_remotes` in `config.toml`.
- `git-error`: git cannot read the remotes. Fix git.

Run `pkm guard` to check again. It exits with code 0 when the vault is safe.

### macOS says "Operation not permitted"

The vault is probably inside a protected folder: `~/Documents`, `~/Desktop`, `~/Downloads` or an iCloud folder. A scheduled job has no access there. Move the vault to `~/.agent-memory`, or run `pkm --root <new path> init` on a new path and copy your `gold/` folder. Then run `pkm --root <new path> schedule install`. Run `pkm doctor` to see the `protected folder` check.

### The first run is slow

The first run harvests the last `backfill_days` days (default 60) and sends every session to the extract model. This can take hours with a local model. A killed run resumes where it stopped. To shorten it, lower `backfill_days` in `config.toml` before the first run.

### `gold/` is still empty after a run

Check these, in order:

1. Sessions need at least `min_user_messages` user messages (default 3). Shorter sessions give no candidates.
2. Look at the last `extract` and `merge` rows in `.state/runs.jsonl`. A `sessions` value of 0 means no input.
3. Merge keeps only lessons that apply outside one project. Read `.state/merge-rejected.jsonl` for the reasons.
4. Only `max_merge_batches` batches run each run. Run `pkm run` again.
5. If merge reports `error`, read the message. `gold/ has uncommitted changes` means you must commit or discard your edits in `gold/`.
