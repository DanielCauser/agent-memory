import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

from agent_memory.resources import data_text

REPO = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("name", ["prompts/merge.md", "prompts/extract.md", "curation-rubric.md",
                                  "instruction-stub.md", "config.template.toml"])
def test_dataText_loadsPackagedFiles(name):
    assert data_text(name).strip()


def test_consoleScript_declared():
    proj = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]
    assert proj["scripts"]["pkm"] == "agent_memory.pkm:main"
    assert proj["dependencies"] == ["duckdb", "pyyaml"]


@pytest.mark.slow
def test_wheel_containsData(tmp_path):
    subprocess.run([sys.executable, "-m", "pip", "wheel", ".", "--no-deps", "-w", str(tmp_path)],
                   cwd=REPO, check=True, capture_output=True)
    wheel = next(tmp_path.glob("*.whl"))
    names = zipfile.ZipFile(wheel).namelist()
    assert "agent_memory/data/prompts/merge.md" in names
    assert "agent_memory/data/curation-rubric.md" in names


def test_noToolsPackageLeft():
    assert not (REPO / "tools").exists()
