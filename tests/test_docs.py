"""The public docs must stay true: no stale setup, valid diagrams, real commands, a valid example note."""
import re
from pathlib import Path

import pytest

from agent_memory import okf
from agent_memory.pkm import build_parser

REPO = Path(__file__).resolve().parent.parent
README = REPO / "README.md"
DOCS = [README, *sorted((REPO / "docs").glob("*.md"))]
INSTALL = "uv tool install git+https://github.com/DanielCauser/agent-memory"


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _subcommands() -> set[str]:
    parser = build_parser()
    for action in parser._actions:
        if getattr(action, "choices", None) and action.dest == "cmd":
            return set(action.choices)
    raise AssertionError("no subcommands found")


def _fences(text: str) -> list[tuple[str, str]]:
    """(info string, body) for every fenced block."""
    out, lines, i = [], text.splitlines(), 0
    while i < len(lines):
        if lines[i].startswith("```"):
            info, body, i = lines[i][3:], [], i + 1
            while i < len(lines) and lines[i] != "```":
                body.append(lines[i])
                i += 1
            out.append((info, "\n".join(body)))
        i += 1
    return out


def test_docs_exist():
    names = {p.name for p in DOCS}
    assert {"README.md", "AGENT-SETUP.md", "HARVESTING.md"} <= names


@pytest.mark.parametrize("needle", ["cross-harness", INSTALL, "pkm init", "pkm schedule install", "OKF", "allowed_remotes",
                                    "pipx install git+https://github.com/DanielCauser/agent-memory"])
def test_readme_contains(needle):
    assert needle in _text(README)


def test_readme_pitch_is_first_line_after_title():
    lines = [ln for ln in _text(README).splitlines() if ln.strip()]
    assert lines[1] == "A cross-harness memory helper for AI coding agents."


def test_quickstart_has_no_git_clone():
    text = _text(README)
    head = re.split(r"^#+ .*Contribut", text, maxsplit=1, flags=re.M)[0]
    assert "git clone" not in head
    for p in DOCS[1:]:
        assert "git clone" not in _text(p), p


@pytest.mark.parametrize("p", DOCS, ids=lambda p: p.name)
@pytest.mark.parametrize("stale", ["bin/pkm", "daily.sh", "tools/", "launchd/com.example"])
def test_no_stale_references(p, stale):
    assert stale not in _text(p)


@pytest.mark.parametrize("p", DOCS, ids=lambda p: p.name)
def test_mermaid_fences_are_well_formed(p):
    lines = _text(p).splitlines()
    open_fence = False
    for ln in lines:
        if ln.startswith("```"):
            if open_fence:
                assert ln == "```", f"{p.name}: fence close must be bare: {ln!r}"
                open_fence = False
            else:
                open_fence = True
                if "mermaid" in ln:
                    assert re.fullmatch(r"```mermaid", ln), f"{p.name}: bad mermaid fence {ln!r}"
    assert not open_fence, f"{p.name}: unclosed fence"
    assert not re.search(r"^```\s*$\n^mermaid\s*$", _text(p), re.M)


def test_readme_has_one_mermaid_diagram():
    assert sum(1 for info, _ in _fences(_text(README)) if info == "mermaid") == 1


@pytest.mark.parametrize("p", DOCS, ids=lambda p: p.name)
def test_no_ascii_art(p):
    text = _text(p)
    assert not re.search("[─-╿]", text)
    prose = re.sub(r"^```mermaid$.*?^```$", "", text, flags=re.S | re.M)
    assert not re.search(r"\+-{3,}\+", prose)
    assert not re.search(r"(^|\s)(-->|<--|==>)(\s|$)", prose)
    assert not re.search(r"^\s*[+|]\s*-{3,}\s*[+]", prose, re.M)


@pytest.mark.parametrize("p", DOCS, ids=lambda p: p.name)
def test_pkm_commands_in_code_blocks_exist(p):
    subs = _subcommands()
    seen = set()
    for info, body in _fences(_text(p)):
        if info == "mermaid":
            continue
        for m in re.finditer(r"\bpkm\s+(?:--root\s+\S+\s+)?([a-z][a-z-]*)", body):
            seen.add(m.group(1))
    assert not (seen - subs), f"{p.name}: unknown pkm subcommands {seen - subs}"


def test_every_subcommand_is_documented_in_readme_or_docs():
    all_text = "\n".join(_text(p) for p in DOCS)
    for sub in _subcommands():
        assert f"pkm {sub}" in all_text, sub


def test_readme_example_note_passes_okf(tmp_path):
    text = _text(README)
    section = text.split("## Note format (OKF v0.3)", 1)[1]
    m = re.search(r"^```markdown\n(.*?)^```$", section, re.S | re.M)
    assert m, "no markdown example under the Note format heading"
    gold = tmp_path / "gold"
    (gold / "corrections").mkdir(parents=True)
    (gold / "corrections" / "no-force-push.md").write_text(m.group(1))
    okf.write_index(gold)
    assert okf.check_bundle(gold) == []


@pytest.mark.parametrize("p", DOCS, ids=lambda p: p.name)
def test_relative_links_resolve(p):
    text = re.sub(r"^```.*?^```$", "", _text(p), flags=re.S | re.M)
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if re.match(r"^(https?:|mailto:|#)", target):
            continue
        path = target.split("#", 1)[0]
        assert (p.parent / path).resolve().exists(), f"{p.name}: broken link {target}"


def test_eval_example_names_a_real_module():
    first = (REPO / "eval" / "recall_cases.example.toml").read_text().splitlines()[0]
    assert "tools." not in first
    assert "python -m agent_memory.eval_recall" in first


def test_agent_setup_requires_a_yes_before_pkm_run():
    text = _text(REPO / "docs" / "AGENT-SETUP.md")
    assert "Never run `pkm run` without a clear yes." in text
    assert "Run the first harvest now?" in text
    assert "Schedule: installed" in text


def test_harvesting_does_not_tell_user_to_export_pkm_batch():
    text = _text(REPO / "docs" / "HARVESTING.md")
    assert "export PKM_BATCH" not in text
    assert "set `PKM_BATCH=1` for every model call themselves" in text


def test_guard_and_privacy_statements_are_accurate():
    readme = _text(README)
    assert "index of your existing notes" in readme
    assert "never sees transcripts" in readme.lower()
    assert "Only `pyproject.toml` triggers the guard" in readme
    assert "cannot override rule 3" in readme


def test_agent_setup_consent_mentions_merge_model_reads_gold():
    text = _text(REPO / "docs" / "AGENT-SETUP.md")
    assert "merge model can read every note in `gold/`" in text


def test_config_template_does_not_claim_pi_example():
    text = (REPO / "agent_memory" / "data" / "config.template.toml").read_text()
    assert "This example uses pi" not in text


def test_scorecard_docs_say_checkout_needed():
    assert "from a checkout" in _text(README)


@pytest.mark.parametrize("needle", ["pkm show", "--page", "Bash(pkm show:*)", "Upgrading an existing install", "PKM_ROOT"])
def test_readme_documents_show_paging_and_upgrade(needle):
    assert needle in _text(README)
