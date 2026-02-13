"""Tests for config module."""

import tempfile
from pathlib import Path

import pytest

from iauaif.config import ProbeConfig, load_config


def test_probe_config_render_body():
    """Body template replaces {identifier} placeholder."""
    config = ProbeConfig(
        url="https://example.com",
        body_template='{"email": "{identifier}"}',
    )
    assert config.render_body("user@test.com") == '{"email": "user@test.com"}'


def test_load_config_from_file():
    """Config loads from YAML file."""
    with tempfile.NamedTemporaryFile(suffix=".yaml", delete=False) as f:
        f.write(b"""
url: https://test.com/api
method: POST
body_template: '{"id": "{identifier}"}'
known_valid: [a@a.com]
known_invalid: [b@b.com]
test_identifiers: [c@c.com]
rounds: 5
""")
        path = f.name

    try:
        config = load_config(path)
        assert config.url == "https://test.com/api"
        assert config.method == "POST"
        assert config.known_valid == ["a@a.com"]
        assert config.rounds == 5
    finally:
        Path(path).unlink()


def test_load_config_missing_file():
    """Missing config file raises FileNotFoundError."""
    with pytest.raises(FileNotFoundError, match="Config file not found"):
        load_config("/nonexistent/path.yaml")
