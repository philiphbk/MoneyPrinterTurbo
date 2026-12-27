"""The API is local by default, and Compose still makes its container reachable."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "configured,environment,expected",
    [
        ("", "", "127.0.0.1"),
        ('listen_host = "192.168.1.5"', "", "192.168.1.5"),
        ('listen_host = "127.0.0.1"', "0.0.0.0", "0.0.0.0"),
    ],
)
def test_listen_host(tmp_path, configured, environment, expected):
    (tmp_path / "config.toml").write_text(configured + "\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-c", "from app.config import config; print(config.listen_host)"],
        cwd=ROOT, capture_output=True, text=True, check=True,
        env={**os.environ, "MPT_HOME": str(tmp_path), "MPT_LISTEN_HOST": environment,
             "PYTHONPATH": str(ROOT)},
    )
    assert result.stdout.split()[-1] == expected


@pytest.mark.parametrize("name", ["", ".release", ".claude"])
def test_compose_api_listens_inside_the_container(name):
    compose = yaml.safe_load((ROOT / f"docker-compose{name}.yml").read_text(encoding="utf-8"))
    api = compose["services"]["api"]
    assert api["environment"]["MPT_LISTEN_HOST"] == "0.0.0.0"
    assert api["ports"] == ["127.0.0.1:8080:8080"]
