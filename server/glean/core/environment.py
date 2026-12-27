"""Load only this repository's user-created .env; never source shell or other projects."""

import os
import re
import stat
from pathlib import Path

PROJECT_ENV = Path(__file__).resolve().parents[2] / ".env"


def load_project_env(path=None):
    path = Path(path) if path is not None else PROJECT_ENV
    if path.is_symlink():
        raise ValueError("Project .env must not be a symlink")
    if not path.exists():
        return
    if not path.is_file():
        raise ValueError("Project .env must be a regular file, not a symlink")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("Project .env permissions must be 0600 (chmod 600 .env)")
    parsed = {}
    for number, line in enumerate(path.read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"Invalid project .env syntax at line {number}")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not re.fullmatch(r"GLEAN_[A-Z0-9_]+", key):
            raise ValueError(f"Only GLEAN_ variables allowed in project .env (line {number})")
        if value.startswith(("'", '"')):
            if len(value) < 2 or value[-1] != value[0]:
                raise ValueError(f"Unclosed .env quote at line {number}")
            value = value[1:-1]
        # Literal values, no interpolation/eval/command substitution. Existing explicit process env wins.
        parsed[key] = value
    for key, value in parsed.items():
        os.environ.setdefault(key, value)
