# Curation rubric (gold vault)

Gold is a small, trusted vault of knowledge that helps an agent in ANY project behave the way the user wants. It is read back at session start, so every note must earn its place. Target: tens of notes, never hundreds.

## 1. Keep only what travels
Keep a candidate only if it is useful beyond the project it came from: a rule about how to work, a stated preference, or a lasting fact about the user's tools, environment or conventions that holds across repos.
Reject, with a reason, anything that is only true inside one product or repo: bug causes and fixes, screen or flow details, build or release specifics, file names, test results, ticket status, who-owns-what, project timelines. Most project-specific notes are rejected for this reason. A project-flavoured candidate is kept only when its lesson generalises (rewrite it so it reads without the project, and put the product name in `applies_to` only if it still matters for finding the note).
When a candidate mixes a general rule with project detail, keep the rule and drop the detail.

## 2. Merge before you create
Check the existing index first. If a note already covers the topic, edit that note (add the new claim, add the candidate id to `sources`) instead of creating a sibling. One topic per note, short (under about 25 lines): the rule, why, how to apply.

## 3. Newer wins
If a newer claim contradicts an older note, the newer claim wins. Mark the older note `status: deprecated`, add `superseded_by: /<folder>/<new-slug>.md` and link back from the new note with `[Title](/<folder>/<new-slug>.md)`. Never delete history silently.

## 4. Lasting rules are proposals, never edits to instruction files
If a candidate is a durable rule that belongs in an instruction file (CLAUDE.md, AGENTS.md), still write the gold note, and also emit a `PROMOTE:` line for the human to review. Never write to instruction files.

## 5. Secrets and personal data
No tokens, passwords, keys, internal hostnames with credentials, or customer or personal data in any note. If a candidate contains any, reject it. Local usernames and machine paths belong only in project notes, not in rules.

## 6. Note format
Path `gold/<corrections|preferences|info>/<slug>.md`. The filename is lowercase kebab-case.
You write these properties: `title`, `description` (one sentence), `scope` (work|personal), `status` (stable|deprecated), `sources` (candidate ids), `tags`, `applies_to`, `triggers`. If `status` is `deprecated`, also write `superseded_by: /<folder>/<slug>.md`.
Do NOT write `type`, `slug`, `category`, `generated` or `updated`. The script sets them. Do NOT write `index.md` or `log.md`. The script writes them.
Link related notes with Markdown links like `[Title](/corrections/other-slug.md)`. Do not use `[[wikilinks]]`.
`applies_to` and `triggers` drive read-back, so make them useful: `applies_to` are lowercase topic/tool/project tags that decide when the note is relevant (e.g. git, docker, python, ci, writing); `triggers` are short phrases a user or agent would say or do when the note matters (e.g. "run tests", "open a pull request", "deploy"). Prefer 2 to 5 of each. The folder sets the kind: corrections (the user fixed or pushed back on the agent), preferences (stated habit), info (lasting fact).
Project notes (`gold/projects/`) are generated; the only edit allowed is prose below the `<!-- merged-context -->` line, and only for facts that explain the project's direction (not a changelog).

## 7. Rejected log
Every candidate that is not kept gets a `REJECT:` line with a specific reason (project-only, bug detail, duplicate of <slug>, too vague, contains secret, stale). "Not useful" is not a reason.
