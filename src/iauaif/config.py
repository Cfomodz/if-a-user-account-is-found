"""Request configuration and YAML loading."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class ProbeConfig:
    """Configuration for a single probe target."""

    url: str
    method: str = "POST"
    headers: dict[str, str] = field(default_factory=dict)
    body_template: str = ""
    known_valid: list[str] = field(default_factory=list)
    known_invalid: list[str] = field(default_factory=list)
    test_identifiers: list[str] = field(default_factory=list)
    rounds: int = 10
    timeout: float = 30.0
    delay: float = 0.5
    follow_redirects: bool = True
    min_effect_ms: float = 1.0

    def render_body(self, identifier: str) -> str:
        """Replace {identifier} placeholder in body template."""
        return self.body_template.replace("{identifier}", identifier)


def load_config(path: str | Path) -> ProbeConfig:
    """Load ProbeConfig from a YAML file."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")

    with path.open() as f:
        data = yaml.safe_load(f)

    if not data:
        raise ValueError("Config file is empty")

    return _parse_config(data)


def _parse_config(data: dict[str, Any]) -> ProbeConfig:
    """Parse a config dict into ProbeConfig."""
    return ProbeConfig(
        url=data.get("url", ""),
        method=data.get("method", "POST").upper(),
        headers=data.get("headers", {}),
        body_template=data.get("body_template", ""),
        known_valid=data.get("known_valid", []),
        known_invalid=data.get("known_invalid", []),
        test_identifiers=data.get("test_identifiers", []),
        rounds=data.get("rounds", 10),
        timeout=float(data.get("timeout", 30.0)),
        delay=float(data.get("delay", 0.5)),
        follow_redirects=data.get("follow_redirects", True),
        min_effect_ms=float(data.get("min_effect_ms", 1.0)),
    )
