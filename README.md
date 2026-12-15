# agent-memory

A cross-harness memory helper for AI coding agents.

agent-memory reads your past sessions from several agent tools. It keeps the lasting lessons in one vault of Markdown notes. Every agent reads the same vault back through the `pkm` command.

## Why it exists

Each harness tool has its own memory, and that memory usually stays inside one project or harness. You give the same correction again and again: "never force-push to main", "use UTC in logs". Each new session, repo or tool starts from zero.

agent-memory collects those lessons once. It keeps only the lessons that apply outside the project they came from. A rule you teach one agent in one harness, then applies in every repo and every tool.

Everything runs on your own machine, with your own agent CLI. The notes use the Open Knowledge Format (OKF) v0.3, so other tools can read them too.

## Supported harnesses

A harness is an agent tool. Harvest reads its session files. Read-back lets the agent recall notes. A preset fills the extract and merge commands in `config.toml`.

| Harness | Harvest | Read-back | Preset |
|---|---|---|---|
| Claude Code | yes | SessionStart hook and `pkm recall` | yes |
| Codex CLI | yes (reader built from public source, not verified on a live install) | instruction file and `pkm recall` | yes (not verified on a live CLI) |
| opencode | yes | instruction file and `pkm recall` | yes (not verified on a live CLI) |
| pi | yes | instruction file and `pkm recall` | yes |
| Copilot CLI | yes | instruction file and `pkm recall` | no |

Copilot CLI has a reader but no preset. To use it for extract or merge, set `cmd` in `config.toml` yourself. `pkm hook` accepts `claude`, `codex`, `opencode` and `pi`. For Copilot CLI, paste the text from `pkm instructions` into its instruction file.

## Quickstart

Install with uv:

```bash
uv tool install git+https://github.com/DanielCauser/agent-memory
```

Or install with pipx:

```bash
pipx install git+https://github.com/DanielCauser/agent-memory
```

Then set up the vault. Replace `<name>` with `claude`, `codex`, `opencode` or `pi`:

```bash
pkm init --harness <name>
pkm schedule install
pkm instructions
pkm hook <name>
pkm doctor
```

What each command does:

| Command | Result |
|---|---|
| `pkm init --harness <name>` | Creates the vault at `~/.agent-memory` with a git repo, `config.toml` and the harness preset. Safe to run again. |
| `pkm schedule install` | Installs a daily job at 07:30. Use `--at HH:MM` to change the time. |
| `pkm instructions` | Prints text for your `CLAUDE.md` or `AGENTS.md`. Paste it yourself. |
| `pkm hook <name>` | Prints the read-back wiring and an allowlist snippet for the harness. Paste it yourself. |
| `pkm doctor` | Checks the setup. The exit code is non-zero if a check fails. A warning does not fail. |
| `pkm show <path>` | Prints one note in full. Use the path that `pkm recall` printed. Add `--personal` to read personal notes. |

`pkm` never edits your instruction files or settings. It prints; you paste.

`pkm doctor` warns until the first run finishes. Run `pkm run` once to start the first harvest. The first run can be slow (see [docs/HARVESTING.md](docs/HARVESTING.md)).

## Hand it to your agent

Your agent can do the setup for you. Give it [docs/AGENT-SETUP.md](docs/AGENT-SETUP.md). The guide lists each step, how to verify it, and what the agent must ask you first.

## How harvesting works

The pipeline has a bronze, silver and gold layout. The schedule runs it once a day.

```mermaid
flowchart LR
    S["Session files<br/>Claude Code, Codex CLI, opencode, pi, Copilot CLI"] -->|harvest| B["bronze/<br/>raw messages"]
    B -->|"extract (cheap model)"| V["silver/<br/>candidate lessons"]
    V -->|"merge (stronger model)"| G["gold/<br/>OKF notes, git commit"]
    P["Plan registry (optional)"] -->|projects| G
    G -->|"pkm recall, pkm context"| A["Agents in any repo"]
```

| Stage | What it does |
|---|---|
| harvest | Reads new messages from each harness, read-only, into Parquet files under `bronze/`. |
| extract | Sends each session to a model in chunks. The model returns candidate lessons. They go to `silver/<date>.jsonl`. |
| projects | Optional. Writes one note per active plan from a JSON registry into `gold/projects/`. |
| merge | Sends new candidates, the curation rubric and an index of existing notes to a model. The model edits notes in `gold/`. The script validates every change and commits it. If validation fails, it resets `gold/` and commits nothing. |
| summary | Appends one status row per run to `.state/runs.jsonl`. |

### The schedule

`pkm run` is the single entry point. It runs all five stages in order. It runs headless, on your own machine, with your own harness CLI.

`pkm schedule install` calls `pkm run` daily through the system scheduler:

- macOS: a launchd LaunchAgent.
- Linux: a systemd user timer. If `systemctl --user` does not work, a crontab line.

Use `pkm schedule status` to see the job and `pkm schedule remove` to delete it. Any other scheduler can call `pkm run` too.

### Which model to use

- Extract (bronze to silver): use a cheap or open-weight model. It reads every long transcript, so cost matters most here. A local model through pi or opencode works. A small hosted model works too.
- Merge (silver to gold): use a stronger model. It decides what is kept, merged or rejected, and it edits your notes.

Edit `[extract] cmd` and `[merge] cmd` in `~/.agent-memory/config.toml` to change the models. The Claude Code preset uses haiku for extract and sonnet for merge.

### Design rules

- The script decides, the model advises, files remember. Each stage is resumable.
- Scope comes from `scope_map` in `config.toml`. The model never decides scope.
- A secret scan checks every claim, snippet and note. A hit drops the item.
- Rules that belong in `CLAUDE.md` or `AGENTS.md` go to `.state/promote-proposal.md` for you to review.
- Model calls run with `PKM_BATCH=1`. Harvest marks those sessions, and extract skips them. The pipeline does not learn from itself.

For state files, logs, re-running one stage and troubleshooting, see [docs/HARVESTING.md](docs/HARVESTING.md).

## Note format (OKF v0.3)

Notes follow the Open Knowledge Format (OKF) v0.3. The vault folder `gold/` is an OKF bundle. Spec, pinned to the version this project uses: [SPEC.md](https://github.com/open-knowledge-format/open-knowledge-format/blob/527e81aff55992be21507e97004286789126f88c/SPEC.md).

Example note, `gold/corrections/no-force-push.md`:

```markdown
---
type: Correction
title: Do not force-push to main
description: Open a pull request instead of force-pushing to main.
tags: [git, github]
applies_to: [git, github]
triggers: ["force push", "rewrite history"]
scope: work
slug: no-force-push
category: correction
status: stable
generated: {by: agent-memory/merge-sonnet, at: "2026-12-01T09:00:00Z"}
sources: [{id: c-1a2b3c, resource: "silver/2026-12-01.jsonl"}]
---
# Do not force-push to main

Do not force-push to main; open a pull request.

**Why:** a force-push removed a teammate's commits.

**How to apply:** on a shared branch, add a new commit or a revert.
```

The merge script sets `type`, `slug`, `category` and `generated`. The model does not write them. `gold/index.md` and `gold/log.md` come from the script too.

`pkm doctor` and the test suite check the bundle with `agent_memory/okf.py`. You can also run the reference validator from the OKF repo. This is from the OKF repo, not verified here:

From a checkout of the OKF repo, run:

```bash
pip install pyyaml
python skills/okf-generate/scripts/validate.py ~/.agent-memory/gold
```

Where agent-memory is stricter than the spec:

- Every concept note has a `type`. The value must match the folder: `corrections` is `Correction`, `preferences` is `Preference`, `info` is `Info`, `projects` is `Project`.
- Every datetime (`generated.at`, `verified[].at`) is a full ISO 8601 datetime with an offset, such as `Z` or `+01:00`.
- The root `index.md` is required and has `okf_version`.

Use `pkm verify <slug>` to record that a human reviewed a note.

## Where your memories live

Your notes live in a vault. The default vault is `~/.agent-memory`. The code and the vault are different folders. The code is the installed tool. The vault is your data.

The tool picks the vault in this order: the `--root` option, the `PKM_ROOT` variable, then `~/.agent-memory`. It never uses the code folder.

The vault has its own git repo. `pkm init` creates it with no remote. agent-memory never adds a git remote. The vault `.gitignore` tracks only `gold/`, `config.toml` and `.gitignore`. Raw sessions in `bronze/` and candidates in `silver/` stay out of git. If git `core.hooksPath` points to another folder, the pre-push hook does not run. `pkm init` and `pkm doctor` warn about this.

The guard keeps your notes away from this project and from public hosts. It stops `pkm init`, `pkm run`, merge and `pkm schedule install` in four cases:

1. The vault is inside the installed `agent_memory` package.
2. The vault is inside an agent-memory checkout.
3. A remote of the vault points at this project.
4. A remote is on a public host (github.com, gitlab.com, bitbucket.org, codeberg.org) and is not listed in `allowed_remotes`.

`allowed_remotes` cannot override rule 3. Nothing lets a vault push to this project.

To push the vault to a private remote, add the remote yourself. Then list its exact URL in `config.toml`:

```toml
allowed_remotes = ["git@example.com:me/my-memory.git"]
```

`pkm init` also installs a `pre-push` hook in the vault. It runs the full `pkm guard`: the vault checks (rules 1 to 4, and git errors) and a check of the push URL. Any problem blocks the push. You can bypass a hook with `git push --no-verify`. The hard guard is in merge, and merge never pushes. Run `pkm guard` to check the vault at any time.

## Read-back: recall, show and pages

Read-back has two steps. The agent controls both.

1. `pkm recall "<query>"` prints one frontmatter summary for each match. It does not print note bodies. A page holds as many summaries as fit in 1,500 characters. The last line gives the page number and the command for the next page.
2. `pkm show <path>` prints one note in full, exactly as stored. Use the path from a summary.

```
- path: projects/widget-router.md
  title: Widget router migration
  description: 'Moving the widget router to the new event bus: blocked on auth.'
  category: project
  tags: [widgets, router]
  triggers: [router, event bus]
  updated: 2026-11-15

page 1 of 3 (24 matches) - next: pkm recall router --page 2
```

Use `--page N` to read page N, counting from 1. Add `--personal` to include personal notes in both commands. `pkm show` refuses paths outside the vault, and notes that recall hides.

`pkm context` is not paged. It still prints short body excerpts at session start.

## Permissions

- Read-back works in sandboxed harnesses. `pkm recall`, `pkm show` and `pkm context` only read the vault. They also try to append to `.state/usage.jsonl`. If the sandbox blocks that write, they carry on without it.
- Headless merge needs edit rights in `gold/` only. The Claude Code preset allows edits and the tools Read, Write, Edit, Glob and Grep. The Codex preset uses `--sandbox workspace-write`. No preset uses a mode that bypasses permissions. After each batch, merge checks that nothing outside `gold/` changed.
- To skip the approval prompt for read-back, add the allowlist snippet from `pkm hook <name>` to your harness settings. For Claude Code it allows `Bash(pkm recall:*)`, `Bash(pkm show:*)` and `Bash(pkm context:*)`.
- The next-page command that `pkm recall` prints starts with `pkm --root <path>` when you gave `--root`. That form does not match `Bash(pkm recall:*)`. Set `PKM_ROOT` in your environment instead of passing `--root`.
- macOS protects `~/Documents`, `~/Desktop`, `~/Downloads` and iCloud folders. A scheduled job can fail there with "Operation not permitted". The default `~/.agent-memory` is not protected. `pkm init` and `pkm doctor` warn if the vault is in a protected folder.

## Privacy

- Harvest reads session files. It never changes them.
- Raw sessions (`bronze/`) and candidates (`silver/`) stay on your machine and out of git.
- Extract sees full transcripts. Use a model you trust, or a local model.
- Merge sends the merge model candidate lessons and snippets (300 characters at most, secret-scanned), the curation rubric and an index of your existing notes. The model runs in `gold/` and can read every note there. It never sees transcripts.
- `pkm run` removes `ANTHROPIC_API_KEY` from the environment of its stages, so `claude` uses your logged-in account.

## Upgrading an existing install

Version 0.2.0 changes the `pkm recall` output and adds `pkm show`. Your installed instructions and allowlists do not change by themselves. Update them once:

```bash
uv tool install --force git+https://github.com/DanielCauser/agent-memory@v0.2.0
pkm instructions
pkm hook <harness>
```

Replace the Personal memory text in your instruction file with the new `pkm instructions` output. Then change your harness as follows:

| Harness | What to change |
|---|---|
| Claude Code | Add `Bash(pkm show:*)` to the allow list in `~/.claude/settings.json`. |
| Codex CLI | Add the `pkm show` rule to `~/.codex/rules/pkm.rules`. |
| opencode | Allow `pkm show *` in the `permission` key of `opencode.json`. |
| pi | Nothing to allow. Approve `pkm show` when pi asks. |
| Copilot CLI | Nothing to allow. Approve `pkm show` when Copilot asks. |

Check the result: run `pkm recall git`, then `pkm show <path>` with a path from the output.

## Upgrading from a pre-release vault

If you used the old clone-and-symlink setup, convert that vault in place:

```bash
pkm --root /path/to/old/vault migrate --dry-run
pkm --root /path/to/old/vault migrate
```

The dry run lists the notes to convert and changes nothing. The real run converts the notes and commits the change in the vault repo. Use `git revert` to undo it.

`pkm migrate` lists the code files left in the vault, such as the `tools`, `bin` and `tests` folders, `.venv` and `pyproject.toml`. Remove all of them yourself, so the vault holds notes only. Nothing is deleted automatically. Only `pyproject.toml` triggers the guard: while it is in the vault, merge is blocked.

`pkm migrate` refuses to run if `gold/` has uncommitted changes, or if the git index has staged changes outside `gold/`. Commit or discard them first. `--dry-run` changes nothing and skips these checks.

## Limits

- The Codex reader is built from public source. It is not verified against a live Codex install.
- The Codex and opencode presets are not verified on a live CLI.
- The pi merge preset is not verified for reading the prompt from stdin.
- macOS is tested. Linux is supported. Windows is not supported.
- Not on PyPI yet. Install from the git URL.
- Python 3.11 or later and git are required.

## Contributing

Clone the repo, create a virtual environment and run the tests:

```bash
git clone https://github.com/DanielCauser/agent-memory
cd agent-memory
python3 -m venv .venv
.venv/bin/pip install -e ".[test]"
.venv/bin/python -m pytest -q -m "not slow"
```

Do not use a checkout as your vault. The guard blocks it.

Quality tools: `python -m agent_memory.eval_recall` scores `pkm recall` on labelled cases (see `eval/recall_cases.example.toml`). `python -m agent_memory.scorecard fixtures` runs your extract model on the session fixtures. Run it from a checkout, because the fixtures are not in the installed package. `python -m agent_memory.review --since YYYY-MM-DD` prints a report of runs and recall usage.

## Licence

MIT. See [LICENSE](LICENSE).
