"""Passwords of PDFs.

Files from S3 are named by their file ID, and their passwords are kept in one private file,
data/s3_passwords.json. A file that a person uploads can still carry its password in its name.
"""

import json
from functools import lru_cache
from pathlib import Path

from app.pipeline.pdf_inspection import password_in_name

STORE = "s3_passwords.json"


@lru_cache(maxsize=4)
def _stored(path: Path, _changed: float) -> dict[str, str]:
    stored: dict[str, str] = json.loads(path.read_text())
    return stored


def password_for(name: str, data_dir: Path) -> str:
    """The password in the file's name, else the stored one of that file ID, else empty."""
    in_name = password_in_name(name)
    store = data_dir / STORE
    if in_name or not store.exists():
        return in_name
    return _stored(store, store.stat().st_mtime).get(Path(name).stem, "")
