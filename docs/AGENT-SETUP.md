# Agent setup guide

This guide is for an AI agent. Follow it to set up agent-memory for a human, end to end.

## Rules

- Never edit the human's `CLAUDE.md`, `AGENTS.md` or harness settings without a clear yes.
- Never add a git remote to the vault.
- Never run `pkm schedule install` without the human's time choice.
- If `pkm doctor` fails, show the output to the human and stop.

## Ask the human first

Ask these four questions. Wait for the answers before step 3.

1. Which harness do you use for extract and merge: `claude`, `codex`, `opencode` or `pi`?
2. At what time of day should the daily harvest run, as HH:MM?
3. Do you want me to install the read-back wiring? For Claude Code this is a SessionStart hook. For other harnesses it is a line in the instruction file. Do you want me to paste the instruction text from `pkm instructions` into your instruction file?
4. Do you want a private git remote for the vault? If yes, you add the remote yourself and you list its URL in `allowed_remotes` in `~/.agent-memory/config.toml`. I will not do either.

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

Verify: exit code 0 and the output starts with `Scheduled daily at <HH:MM>`. Then run `pkm schedule status`. The output must say `installed`. If the output says `not loaded` or `not enabled`, show it to the human and stop.

### 6. Show the read-back wiring

Run `pkm instructions` and `pkm hook <name>`.

Verify: both exit with code 0 and print text. Show the output to the human.

Only if the human said yes to question 3: add the printed text to the file the output names. Merge JSON into existing settings, never overwrite them. Show the human the exact change first.

### 7. Run the first harvest

Run `pkm run`. The first run can take a long time, because it reads up to 60 days of sessions. Tell the human before you start.

Verify: exit code 0. Then run `tail -n 1 ~/.agent-memory/.state/runs.jsonl`. The last row has `"stage": "daily"` and a `status` of `ok`, `noop` or `skipped`. If the status is `error`, show the row and the log file `~/.agent-memory/.state/logs/daily-<date>.log`, then stop.

### 8. Check again

Run `pkm doctor`.

Verify: exit code 0 and no `FAIL` line. The `schedule` and `last run` lines now start with `OK`.

### 9. Test read-back

Run `pkm recall git`.

Verify: exit code 0. The output can be empty if the vault has no matching notes yet.

## Done

Tell the human: the vault path, the schedule time, and which of the optional steps you did not do. Do not claim anything you did not verify.
