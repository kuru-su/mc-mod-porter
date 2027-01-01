"""Shared HTTP fetch-with-disk-cache helpers used by mappings.py,
fabric_mappings.py, scaffold.py and tools.py. Deliberately just urllib + a
cache file: these are small, infrequent, official-source downloads, not a
general HTTP client.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.request
from pathlib import Path

from modporter import ModPorterError, __version__

USER_AGENT = f"mc-mod-porter/{__version__}"

# Version listings gain entries over time, so they expire. Everything else we
# cache (jars, mappings of a given build) never changes once published.
LISTING_MAX_AGE = 24 * 3600


def _home_dir() -> Path:
    """Where downloads live: $MODPORTER_HOME, else the source checkout, else
    the user's cache folder (a pip install must not write into site-packages)."""
    if os.environ.get("MODPORTER_HOME"):
        return Path(os.environ["MODPORTER_HOME"]).expanduser()
    checkout = Path(__file__).resolve().parent.parent
    if (checkout / "pyproject.toml").exists():
        return checkout
    return Path.home() / ".cache" / "mc-mod-porter"


HOME_DIR = _home_dir()


class IntegrityError(ModPorterError):
    """Raised when a download doesn't match its expected checksum."""


def verify(data: bytes, expected: str, what: str) -> None:
    """Checks data against a hex sha1 or sha256 (told apart by length)."""
    algorithm = "sha1" if len(expected) == 40 else "sha256"
    actual = hashlib.new(algorithm, data).hexdigest()
    if actual != expected:
        raise IntegrityError(
            f"{what}: {algorithm} mismatch, expected {expected}, got {actual}. "
            "Refusing to use this file."
        )


def write_atomic(path: Path, data: bytes) -> None:
    """An interrupted run must not leave a half-written file that later runs
    would trust as a cache hit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def fetch_bytes(
    url: str,
    cache_path: Path,
    *,
    force: bool = False,
    max_age: float | None = None,
    checksum: str | None = None,
) -> bytes:
    cached = cache_path.exists()
    expired = cached and max_age is not None and time.time() - cache_path.stat().st_mtime > max_age
    if cached and not force and not expired:
        return cache_path.read_bytes()

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = resp.read()
    except OSError as e:
        if expired and not force:
            return cache_path.read_bytes()  # offline: an old listing beats none
        raise ModPorterError(f"could not download {url}: {e}") from e
    if checksum:
        verify(data, checksum, url)
    write_atomic(cache_path, data)
    return data


def fetch_text(url: str, cache_path: Path, **kwargs) -> str:
    return fetch_bytes(url, cache_path, **kwargs).decode("utf-8")


def fetch_json(url: str, cache_path: Path, **kwargs) -> object:
    return json.loads(fetch_text(url, cache_path, **kwargs))
