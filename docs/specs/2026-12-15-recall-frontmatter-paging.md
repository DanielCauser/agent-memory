# Spec: frontmatter-only recall, `pkm show`, and paged results

## Problem Statement

`pkm recall` puts note bodies into the agent's context. The agent did not choose those bodies. It only wanted to find out which memories are relevant. Body text uses budget that summaries of other matches could use. Also, only the top 5 matches are visible. If none of them fit, the agent cannot see what ranks below them.

The user is concerned about context growth. The vault uses OKF frontmatter, which is written for AI readers. The frontmatter alone should be enough for the agent to decide whether to use a memory.

## Solution

Search and read become two steps, and the agent controls both:

1. `pkm recall "<query>"` returns only a frontmatter summary for each match. Each page fills the recall character budget with as many summaries as fit. A footer shows the page count and the command for the next page.
2. The agent reads the summaries and decides which memories it needs.
3. `pkm show <path>` returns the full original Markdown of one memory. The agent reads it before acting on that memory.
4. If information is still missing, the agent runs the next-page command from the footer.

The agent instructions describe this flow. The docs explain, per harness, how to let `pkm show` run without an approval prompt.

## User Stories

1. As an agent, I want recall to return only frontmatter summaries, so that a search does not fill my context with bodies I did not choose.
2. As an agent, I want each summary to show path, title, description, category, tags, triggers and last-updated date, so that I can judge relevance without opening the note.
3. As an agent, I want summaries to leave out empty fields, so that no characters are spent on blank keys.
4. As an agent, I want provenance fields such as `generated` and `sources` left out of summaries, so that the output holds only what I need to decide.
5. As an agent, I want each page to hold as many summaries as fit in the budget, so that short notes give me more candidates per call.
6. As an agent, I want each page to stay within the recall character budget, so that one call cannot grow my context without limit.
7. As an agent, I want summaries in strict rank order with no gaps, so that a long summary never causes a lower-ranked one to appear before it.
8. As an agent, I want a page to always hold at least one summary, so that one very long note cannot block paging.
9. As an agent, I want summaries that are valid YAML even when a title or description holds colons, quotes or line breaks, so that I can read them reliably.
10. As an agent, I want a footer with the current page, the page count and the match count, so that I know whether more matches exist.
11. As an agent, I want the footer to give the exact next-page command, quoted safely for the shell, so that I can run it as printed.
12. As an agent, I want the next-page command to keep `--root` and `--personal` when I used them, so that the next page searches the same vault with the same visibility.
13. As an agent, I want no "next" hint on the last page, so that I know when to stop.
14. As an agent, I want a page past the end to return a clear message with the page count, so that I do not mistake it for "no matches".
15. As an agent, I want page contents to stay the same between calls when the vault has not changed, so that I do not see a match twice or miss one.
16. As an agent, I want notes whose description matches my query to rank higher, so that the summary I see explains why the note matched.
17. As an agent, I want `pkm show <path>` to accept the path exactly as recall prints it, so that I can copy it without changes.
18. As an agent, I want `pkm show` to print the original Markdown with its frontmatter, so that I also see sources, scope, status and verification, and any text above the first heading.
19. As a user, I want `pkm show` to refuse paths outside the gold vault, including through symlinks, so that an agent cannot use it to read other files.
20. As a user, I want `pkm show` to refuse personal notes unless `--personal` is given, so that it follows the same privacy rule as recall.
21. As a user, I want `pkm show` to refuse archived, dashboard, reserved and inactive-status notes, so that it shows only what recall can return.
22. As a user, I want `pkm show` to give the same error for a hidden note and a missing note, so that it does not reveal that a personal note exists.
23. As an agent, I want `pkm show` errors on stderr with a non-zero exit code, so that I can tell a failure from content.
24. As a user, I want every usage-log record to name its command (recall, show or context), so that reports count each kind correctly.
25. As a user, I want recall records to hold the page number, so that I can see whether agents use paging.
26. As a user, I want show records to hold the path, so that I can see which memories agents actually read.
27. As a user, I want the usage report to count recalls, shows and context pushes separately, and to still read old records, so that my history stays correct.
28. As a user, I want `pkm show` to work in a read-only or sandboxed vault, so that a failed usage-log write does not break it.
29. As a Claude Code user, I want `pkm hook claude` to allow `pkm show` without a prompt, so that the read step does not stop for approval.
30. As a Codex user, I want the Codex hook output to allow `pkm show` the same way it allows `pkm recall`, so that both harnesses behave the same.
31. As a user of opencode, pi or Copilot CLI, I want the docs to tell me what to change for `pkm show`, so that I know what each harness needs.
32. As an existing user, I want the docs to tell me to update my installed instructions and allowlists, so that my agents learn the new flow.
33. As a user of any supported harness, I want the instruction text to say "read with `pkm show` before acting on a memory", so that agents do not act on summaries alone.
34. As a user, I want the instruction stub to keep the rule "don't browse the vault directly", so that agents use `pkm show` instead of reading files themselves.
35. As a user, I want `pkm context` to keep its current output, so that the SessionStart context still gives short body excerpts.
36. As a maintainer, I want `eval_recall` to keep working, with its help text updated, so that I can still measure ranking quality.
37. As a maintainer, I want `pkm show` and `--page` documented, so that the docs tests pass and users can find the commands.
38. As an agent, I want a query with no matches to behave as it does today, so that existing callers see no change for that case.

## Implementation Decisions

- **Ranking.** The sort order (score, then recency, then path) does not change. One scoring change: a query token found in the note's `description` earns the same weight as a token found in the title. Paging slices the ranked list.
- **Recall output changes from note excerpts to frontmatter summaries.** One block per match. Each block holds these keys, in this order: path, title, description, category, tags, triggers, updated. Empty keys are left out. Title, description and category use the same fallbacks as today (heading or filename for title, first body sentence for description, folder for category). Tags include the legacy `applies_to` values. `updated` is the recency date recall already uses (`generated.at`, else legacy `updated`), as `YYYY-MM-DD`.
- **Block format.** Each block is a one-item YAML list produced by a YAML serializer, never by string interpolation. The output must parse as YAML. Example:

  ```
  - path: projects/widget-router.md
    title: Widget router migration
    description: 'Moving the widget router to the new event bus: blocked on auth.'
    category: project
    tags: [widgets, router]
    triggers: [router, event bus]
    updated: 2026-11-15
  ```

- **Pages are packed by budget.** The page budget is the existing 1,500-character recall budget. Pages are built in rank order: add blocks until the next block does not fit, then start a new page. A block that does not fit is never skipped, so rank order has no gaps. A page always holds at least one block. If one block alone is over the budget, its description is cut at a word boundary and ends with "…". If it is still over, its title is cut the same way. Then its `triggers` entries, then its `tags` entries, are dropped from the end. Path is never cut. All pages are computed on each call, so the page count is known. Pages are stable while the vault does not change.
- **Footer.** It goes after the blocks and is not counted in the budget. If a next page exists: `page 1 of 3 (24 matches) - next: <command>`. On the last page: `page 3 of 3 (24 matches)`. The command is built from the effective arguments: it is `pkm`, then `--root <root>` if the call gave one, then `recall`, the query, `--personal` if given, and `--page N+1`. Each argument is quoted for a POSIX shell. If the query starts with `-`, the options come first and the query follows a `--` argument.
- **`--page N` option on recall.** Pages are numbered from 1. The default is 1. A value below 1 is an argument error. A page past the end prints `no matches on page N (3 pages, 24 matches)` on stdout and exits 0.
- **No matches.** Recall prints nothing and exits 0, as today.
- **New `show` subcommand.** Usage: `pkm show <path> [--personal]`. The path is relative to the gold folder, as recall prints it. It prints the note file exactly as stored, frontmatter included.
- **`show` visibility and path safety.** One shared rule decides whether a single note is visible. Recall's note loading and `show` both use it, so they cannot drift apart. The rule: the note sits in a subfolder of gold; it is not a reserved file; no folder in its path is `_dashboards` or `archive`; its status is not excluded; and it is not personal unless `--personal` is given. `show` checks one file and does not scan the vault. It refuses any path that does not end in `.md`, because recall only returns Markdown notes. It resolves the path, symlinks included, and refuses it unless the resolved file is a `.md` file inside the resolved gold folder. It applies the visibility rule to both the path as given and the resolved path. Absolute paths and `..` paths that leave gold are refused.
- **Malformed frontmatter.** Today recall treats unreadable frontmatter as empty, so a broken personal note can appear in results. This change keeps that behaviour for both commands, to stay consistent with recall. (Builder's note: flag it in the PR. Fixing it is a separate change.)
- **`show` errors.** A missing note, a hidden note and a path outside gold all print one message, `no such note: <path>`, on stderr, and exit 1.
- **Usage log.** Every record gains a `cmd` field: `recall`, `show` or `context`. Recall records also hold `page`. Show records hold `path`. All use the existing best-effort logger, so a failed write never breaks the command.
- **Usage report.** The report counts recalls, shows and context pushes per harness. It classifies by `cmd`. For old records without `cmd`, it keeps today's rule: no `query` means a context push.
- **Harness presets.** The Claude Code allowlist snippet and the Codex prefix rule add `pkm show`. Preset instruction lines that mention `pkm recall` also mention `pkm show`. The opencode and pi permission guidance names `pkm show` next to `pkm recall`.
- **Instruction stub.** Keep the existing rules. Add the flow: run `pkm recall "<topic>"` and read the summaries. Run `pkm show <path>` before you act on a memory. If information is still missing, run the next-page command from the footer. State that both commands only read the vault.
- **Docs.** Document `pkm show` and `--page` where recall is documented. Add a per-harness section on what to change for `pkm show`, covering all five harnesses. Tell existing users to re-run `pkm instructions` and `pkm hook <harness>` and update their installed copies.
- **`pkm context` does not change.** It keeps the headings-first excerpt output from the shared renderer.
- **`eval_recall`.** Its API does not change. Its help text no longer says recall returns 5 results.

## Testing Decisions

- **One test seam: the CLI entry point.** Tests call the `pkm` main function with `--root <tmp vault>` and a subcommand, then check stdout, stderr and the exit code. This is the highest seam, and it shows exactly what an agent sees.
- **A good test checks external behaviour only.** It asserts on printed output, exit codes and log records, not on internal helpers. Each test builds a small vault in a temp folder with note files.
- **Behaviours to cover:**
  - Recall output parses as YAML, holds the agreed keys and no body text.
  - Titles and descriptions with colons, quotes and line breaks still parse.
  - Empty keys and provenance fields are left out.
  - Packing: every page stays within the budget; ranks are in order with no gaps; short notes give more blocks per page than long ones.
  - One oversize note: it gets its own page, cut to the budget, and paging continues after it.
  - Footer on first, middle and last pages. The next-page command, run as printed, returns the next page. This includes a query with quotes and spaces, `--root`, and `--personal`.
  - A page past the end prints the message. `--page 0` is an argument error.
  - A token found only in a note's description raises its rank.
  - `show` prints the file exactly as stored.
  - `show` refuses `..` paths, absolute paths, a symlink inside gold that points outside, a symlink that points into `archive`, reserved files, personal notes without `--personal`, and inactive notes. All give the same message and exit 1.
  - Log records hold `cmd`, plus `page` for recall and `path` for show. A vault without `config.toml` writes no log. A failed log write does not change the output.
  - The usage report counts each command correctly with new records and with old records that have no `cmd`.
  - `pkm hook claude` and the Codex hook output include `pkm show`.
- **Prior art.** Existing CLI tests already use this seam: the tests for init, doctor, guard, migrate and schedule call main and check output. The docs tests check that every subcommand is documented somewhere in the README or docs.
- **Existing tests.** The function-level recall tests and the renderer tests stay where they still apply. The renderer still serves `pkm context`. Recall tests that assert body text in recall output change to match the new format.

## Out of Scope

- Scoring changes other than the `description` weight. No stemming or fuzzy matching.
- Changes to `pkm context` output.
- Flags to change the character budget.
- Lookup by slug or title in `pkm show`. It takes the path only.
- Showing several notes in one `pkm show` call.
- Changes to OKF frontmatter fields, or rules that enforce `description` quality.
- Fixing how malformed frontmatter is handled.
- An evaluation of agent behaviour. The usage log will show whether agents call `show`.
- Windows support. The README already states it is not supported.

## Further Notes

- The headings-first change to the shared renderer (made earlier, still uncommitted on `main`) is the base for this work. Commit it first.
- `description` becomes the main field agents judge relevance by. Notes without one fall back to the first body sentence. A later change could flag missing descriptions in `pkm doctor`.
- A second opinion (GPT-6.1, 2026-12-15) reviewed the first draft. This revision takes in its findings on the budget, `show` output, escaping, path safety, usage reporting and harness coverage.
