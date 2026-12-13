from pathlib import Path

from agent_memory.config import load_config

REPO = Path(__file__).resolve().parent.parent


def test_loadConfig_defaultsAndEnvRoot(pkm_root):
    cfg = load_config()
    assert cfg.root == pkm_root
    assert cfg.scope_map == {}
    assert cfg.default_scope == "work"
    assert cfg.extract_cmd == "pi -p"
    assert cfg.merge_cmd == "claude -p --model sonnet"
    assert cfg.quiet_hours == 2
    assert cfg.backfill_days == 60


def test_gitignore_excludesBronzeSilverState():
    lines = (REPO / ".gitignore").read_text().splitlines()
    joined = "\n".join(lines)
    for name in ("bronze", "silver", ".state"):
        assert name in joined


def test_goldIsVaultRoot_noBronzeInside():
    gold = REPO / "gold"
    assert gold.is_dir()
    assert not (gold / "bronze").exists()
    for sub in ("projects", "corrections", "preferences", "info"):
        assert (gold / sub).is_dir()
