from pathlib import Path

from agent_memory.config import load_config, resolve_root

REPO = Path(__file__).resolve().parent.parent


def test_resolveRoot_flagBeatsEnvBeatsDefault(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PKM_ROOT", str(tmp_path / "env"))
    assert resolve_root(tmp_path / "flag") == (tmp_path / "flag").resolve()
    assert resolve_root() == (tmp_path / "env").resolve()
    monkeypatch.delenv("PKM_ROOT")
    assert resolve_root() == (tmp_path / "home" / ".agent-memory").resolve()


def test_resolveRoot_neverCodeDir(tmp_path, monkeypatch):
    monkeypatch.delenv("PKM_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert resolve_root() == (tmp_path / ".agent-memory").resolve()
    assert resolve_root() != REPO
    assert load_config().root == (tmp_path / ".agent-memory").resolve()


def test_loadConfig_tablesBeatFlatKeys(tmp_path):
    (tmp_path / "config.toml").write_text(
        'extract_cmd = "a"\nmerge_cmd = "c"\n[extract]\ncmd = "b"\n[merge]\ncmd = "d"\n')
    cfg = load_config(tmp_path)
    assert cfg.extract_cmd == "b"
    assert cfg.merge_cmd == "d"


def test_loadConfig_flatKeysStillLoad(tmp_path):
    (tmp_path / "config.toml").write_text('extract_cmd = "a"\nmerge_cmd = "c"\n')
    cfg = load_config(tmp_path)
    assert (cfg.extract_cmd, cfg.merge_cmd) == ("a", "c")


def test_loadConfig_readsHealthUrlAndAllowedRemotes(tmp_path):
    (tmp_path / "config.toml").write_text(
        'allowed_remotes = ["git@x:y.git"]\n[extract]\nmodel_health_url = "http://h/v1/models"\n')
    cfg = load_config(tmp_path)
    assert cfg.model_health_url == "http://h/v1/models"
    assert cfg.allowed_remotes == ["git@x:y.git"]
    d = load_config(tmp_path / "none")
    assert d.model_health_url == "" and d.allowed_remotes == []
