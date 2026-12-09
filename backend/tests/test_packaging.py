"""Deployment packaging checks."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _requirements() -> set[str]:
    lines = (ROOT / "backend" / "requirements.txt").read_text().splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


def test_requirements_in_sync():
    tomllib = pytest.importorskip("tomllib")  # Python 3.11+
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert set(project["dependencies"]) == _requirements()


def test_vercel_config_points_at_entrypoint():
    config = json.loads((ROOT / "vercel.json").read_text())
    assert set(config["functions"]) == {"index.py"}
    assert (ROOT / "index.py").exists()
    assert config["functions"]["index.py"]["maxDuration"] <= 300  # Hobby limit


def test_vercel_entrypoint_imports_from_any_directory(tmp_path):
    """Import index.py the way Vercel does: from the project root, VERCEL=1, no backend/ on
    the path, and a temporary DB location. It must expose a Flask `app` and serve /health."""
    code = (
        "import runpy; ns = runpy.run_path('index.py'); app = ns['app'];"
        "r = app.test_client().get('/health'); print(r.status_code, r.get_json()['database'])"
    )
    env = {"VERCEL": "1", "TMPDIR": str(tmp_path), "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().endswith("200 ok")
    assert (tmp_path / "court_data.db").exists()
