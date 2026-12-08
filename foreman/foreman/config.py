"""Load config/foreman.yaml plus secrets from ~/.config/foreman/env."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = REPO_ROOT / "config" / "foreman.yaml"
ENV_FILE = Path(os.environ.get("FOREMAN_ENV_FILE", "~/.config/foreman/env")).expanduser()


def load_env_file(path: Path = ENV_FILE) -> None:
    """Read KEY=VALUE lines into os.environ without overriding what is already set."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip().removeprefix("export ").strip(), value)


@dataclass
class Config:
    raw: dict = field(default_factory=dict)

    @property
    def base_url(self) -> str:
        return self.raw["gateway"]["base_url"].rstrip("/")

    @property
    def api_key(self) -> str:
        return os.environ.get(self.raw["gateway"].get("api_key_env", ""), "none") or "none"

    def role_model(self, role: str) -> str:
        return self.raw["roles"][role]

    @property
    def harness(self) -> dict:
        name = os.environ.get("FOREMAN_HARNESS", self.raw.get("harness", "builtin"))
        spec = dict(self.raw["harnesses"][name])
        spec["name"] = name
        return spec

    @property
    def loop(self) -> dict:
        return self.raw["loop"]

    def path(self, key: str) -> Path:
        p = Path(os.path.expanduser(self.raw["workspace"][key]))
        if key in ("root", "logs"):
            p.mkdir(parents=True, exist_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def notify(self) -> dict:
        return self.raw.get("notify", {})

    @property
    def api(self) -> dict:
        return self.raw.get("api", {})


def load(path: str | os.PathLike | None = None) -> Config:
    load_env_file()
    path = Path(path or os.environ.get("FOREMAN_CONFIG", DEFAULT_CONFIG))
    with open(path) as f:
        return Config(yaml.safe_load(f))
