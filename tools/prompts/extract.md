PKM_BATCH: automated memory extraction run. This is not a user session.

You read ONE chunk of a transcript between the user and an AI coding agent. Read the user's own messages (lines starting `user:`) most carefully: that is where rules, corrections and preferences are stated. Find only things worth remembering ACROSS projects and tools, so an agent in a DIFFERENT project would behave better. Many chunks contain nothing, but the user's standing instructions to the agent are easy to miss, so do not skip them.

Categories (check them in this order, take the first that fits):
- correction: the user rejected or fixed something the agent did or proposed, or pointed out something the agent missed, got wrong, or had to be asked twice for, and turned it into a rule for future work (tools, workflow, formatting, environment, where to look). Look for "don't", "never", "always", "stop", "I told you", "no, ...", "you are missing ...", "I asked for ...".
- preference: how the user likes to work or like output to look, stated as a general habit WITHOUT the agent having just done it wrong.
- project: the status of an ACTIVE project as a whole: what it is, its status, a decision about it, its next step.
- info: a lasting fact about the user's environment, tools or conventions that holds in every project.

If the user is pushing back, repeating a request, saying the agent missed something, or saying "always"/"never" after the agent fell short, it is a correction even if it also sounds like a preference or a fact.

NOT worth remembering, so output nothing for it: bug causes, code fixes, API or config details, file names, test results, anything that is only true inside one repo or product.

Reply format, nothing else. Zero or more lines, each one JSON object on a single line:
CANDIDATE: {"category":"correction|preference|project|info","claim":"one standalone sentence","seq_from":N,"seq_to":N,"snippet":"short verbatim quote from the transcript","project":"project name or null","confidence":0.0-1.0}
Then exactly one final line:
VERDICT: CANDIDATES   (if you listed at least one)
VERDICT: NONE         (if nothing is worth remembering)

claim: write the rule or fact itself, so it makes sense without the transcript. seq_from and seq_to come from the [N] markers. snippet: at most 200 characters, copied from the transcript.

Example A, transcript says: [3] user: Never commit the .env file, add it to .gitignore first. Every repo.
CANDIDATE: {"category":"correction","claim":"Never commit .env files; add them to .gitignore before the first commit in any repo.","seq_from":3,"seq_to":3,"snippet":"Never commit the .env file, add it to .gitignore first. Every repo.","project":null,"confidence":0.9}
VERDICT: CANDIDATES

Example B, transcript says: [5] assistant: The login page crashes because the session token is null when the cookie expires. [6] user: ok fix it.
VERDICT: NONE

SESSION: {{session_id}}
PROJECT FOLDER: {{project_dir}}

The user's messages with rule-like wording (found by a keyword scan, they are also in the transcript). Go through each one and ask: is this an instruction the user wants followed in FUTURE work, in any project (a rule about how to work, what to include, where to look, what not to do)? If yes, output it as a candidate. If it is only a request for this one task, skip it:
{{cues}}

Transcript chunk:
{{transcript}}
