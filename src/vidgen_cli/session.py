"""Remembers which user the CLI acts as, per database (like `gh auth login`, but local)."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path


def _path() -> Path:
    return Path(os.environ.get("VIDGEN_CLI_SESSION", "~/.vidgen/cli-session.json")).expanduser()


def load(database_url: str) -> uuid.UUID | None:
    path = _path()
    if not path.exists():
        return None
    value = json.loads(path.read_text()).get(database_url)
    return uuid.UUID(value) if value else None


def save(database_url: str, user_id: uuid.UUID | None) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(path.read_text()) if path.exists() else {}
    if user_id is None:
        data.pop(database_url, None)
    else:
        data[database_url] = str(user_id)
    path.write_text(json.dumps(data, indent=2))
