# agent-memory

Python CLI `pkm`. It keeps AI-agent memories in an OKF vault. Run tests with `.venv/bin/python -m pytest -q`.

## Specs

- Write each spec to `docs/specs/YYYY-MM-DD-<topic>.md`.
- Open a GitHub issue with the same text and the label `ready-for-agent`.
- If the spec changes, update the file and the issue body together.
- Test through the CLI entry point: call `pkm.main([...])` and check stdout, stderr and the exit code.

## Ship a change

1. Start from a clean `main`. Create a worktree and a branch for the change.
2. Write the failing test first. Then write the code. Run the full suite.
3. If the change is a release, set `version` in `pyproject.toml`. That is the only place the version lives.
4. Push the branch. Open a pull request. Put `Closes #<issue>` in the description.
5. Wait for CI. It runs macOS and Ubuntu on Python 3.11 and 3.12. `main` has no branch protection, so you must check that CI is green before you merge.
6. Review the diff with `/code-review`. Then check it against the spec issue.
7. Merge the pull request.

## Release

There is no PyPI package. Users install from the git URL. The tag pins an install.

1. Make sure `main` holds the merged change and `pyproject.toml` holds the new version.
2. Tag the merge commit `vX.Y.Z`. Push the tag.
3. Run `gh release create vX.Y.Z`. Use the layout of the previous release: Highlights, Install (commands pinned to the tag), Limits.
4. If the change alters command output or adds a command, add an Upgrading section. It tells users to re-run `pkm instructions` and `pkm hook <harness>`, and to update their installed copies.
5. On your own machine, run `uv tool install --force git+https://github.com/DanielCauser/agent-memory@vX.Y.Z`.
6. Check the install: run `pkm doctor`, then one `pkm recall` call.

## Version numbers

Before 1.0, a bug fix is a patch bump. A command-output change or a new command is a minor bump. The owner decides the number.
