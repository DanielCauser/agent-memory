import pytest


@pytest.fixture
def pkm_root(tmp_path, monkeypatch):
    monkeypatch.setenv("PKM_ROOT", str(tmp_path))
    return tmp_path
