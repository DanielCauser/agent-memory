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


def test_repo_containsNoVaultData():
    for name in ("gold", "bronze", "silver", "config.toml"):
        assert not (REPO / name).exists()
    lines = (REPO / ".gitignore").read_text().splitlines()
    for entry in ("gold/", "bronze/", "silver/", ".state/", "/config.toml"):
        assert entry in lines
