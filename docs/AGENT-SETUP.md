# Agent setup guide

This guide is for an AI agent. Follow it to set up agent-memory for a human, end to end.

## Rules

- Never edit the human's `CLAUDE.md`, `AGENTS.md` or harness settings without a clear yes.
- Never add a git remote to the vault.
- Never run `pkm schedule install` without the human's time choice.
- Never run `pkm run` without a clear yes.
- If `pkm doctor` fails, show the output to the human and stop.

## Ask the human first

Ask these six questions. Wait for the answers before step 3.

1. Which harness runs extract and merge: `claude`, `codex`, `opencode` or `pi`?
2. At what time of day should the daily harvest run, as HH:MM?
3. Which harness should read the notes back: `claude`, `codex`, `opencode`, `pi` or Copilot CLI? It can differ from question 1. Copilot CLI needs no hook step.
4. May I paste the text from `pkm instructions` and `pkm hook` into your instruction file or settings?
5. Do you want a private git remote for the vault? If yes, you add the remote yourself. You also list its URL in `allowed_remotes` in `~/.agent-memory/config.toml`. I will do neither.
6. Run the first harvest now? It reads your last 60 days of sessions. It sends full transcripts to your extract model. It sends candidate lessons, snippets, the rubric and an index of your notes to your merge model. The merge model can read every note in `gold/`.

## Steps

### 1. Check the requirements

Run `python3 --version` and `git --version`.

Verify: Python is 3.11 or later and git prints a version. If not, tell the human and stop.

### 2. Install pkm

Run one of these:

```bash
uv tool install git+https://github.com/DanielCauser/agent-memory
```

```bash
pipx install git+https://github.com/DanielCauser/agent-memory
```

Verify: `pkm --help` exits with code 0 and lists `init`, `run`, `schedule` and `doctor`. If `pkm` is not found, add the tool bin folder to PATH (`uv tool update-shell` for uv, `pipx ensurepath` for pipx).

### 3. Create the vault

Run `pkm init --harness <name>` with the harness from question 1.

Verify: exit code 0 and the last line is `Vault ready at <path>`. The default path is `~/.agent-memory`. If a line starts with `warning:`, show it to the human. If the command fails, show the message and stop.

### 4. Check the setup

Run `pkm doctor`.

Verify: exit code 0. Each line starts with `OK`, `WARN` or `FAIL`. Warnings for `schedule` and `last run` are expected now. A `binaries` failure means the extract or merge CLI is not on PATH: show the line and stop. If any line starts with `FAIL`, show the full output and stop.

### 5. Install the schedule

Run `pkm schedule install --at <HH:MM>` with the time from question 2.

Verify: exit code 0 and the output starts with `Scheduled daily at <HH:MM>`. Then run `pkm schedule status`. The output must start with `Schedule: installed`. If the output says `not loaded` or `not enabled`, show it to the human and stop.

### 6. Show the read-back wiring

Run `pkm instructions`. Then run `pkm hook <name>` with the harness from question 3. Skip `pkm hook` for Copilot CLI.

Verify: each command exits with code 0 and prints text. Show the output to the human.

Only if the human said yes to question 4, add the printed text to the file the output names. Merge JSON into existing settings. Never overwrite them. Show the human the exact change first.

### 7. Run the first harvest

Only if the human said yes to question 6, run `pkm run`. Otherwise skip this step. The scheduled job then does the first run.

Warn the human: the first run reads up to 60 days of sessions. It can take hours. It can outlast the timeout of your tool. The safer option: let the scheduled job do the first run, or ask the human to run `pkm run` in their own terminal.

Verify: exit code 0. Then run `tail -n 1 ~/.agent-memory/.state/runs.jsonl`. The last row has `"stage": "daily"`. Its `status` is `ok`, `noop` or `skipped`. If the status is `error`, show the row and the log `~/.agent-memory/.state/logs/daily-<date>.log`. Then stop.

### 8. Check again

Run `pkm doctor`.

Verify: exit code 0 and no `FAIL` line. The `schedule` line starts with `OK`. If step 7 ran, the `last run` line starts with `OK`. Otherwise it still warns.

### 9. Test read-back

Run `pkm recall git`.

Verify: exit code 0. The output can be empty if the vault has no matching notes yet. If the output lists a `path:`, run `pkm show <path>`. The exit code must be 0 and the output is the full note.

## Done

Tell the human the vault path and the schedule time. Name each step you skipped. Do not claim anything you did not verify.
