"""Shared HTTP fetch-with-disk-cache helpers used by mappings.py,
fabric_mappings.py, and tools.py. Deliberately just urllib + a cache file —
no session state, no retries-with-backoff complexity; these are small,
infrequent, official-source downloads, not a general HTTP client.
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

USER_AGENT = "mc-mod-porter/0.1 (personal migration-assistant tool)"


def fetch_bytes_nocache(url: str, *, timeout: int = 60) -> bytes:
    """Like fetch_bytes but never touches disk — for callers (tools.py) that
    need to verify content (e.g. a checksum) before deciding whether it's
    safe to persist at all."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_bytes(url: str, cache_path: Path, *, force: bool = False) -> bytes:
    if cache_path.exists() and not force:
        return cache_path.read_bytes()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_bytes(data)
    return data


def fetch_text(url: str, cache_path: Path, *, force: bool = False) -> str:
    if cache_path.exists() and not force:
        return cache_path.read_text(encoding="utf-8")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        text = resp.read().decode("utf-8")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(text, encoding="utf-8")
    return text


def fetch_json(url: str, cache_path: Path, *, force: bool = False) -> object:
    return json.loads(fetch_text(url, cache_path, force=force))


def fetch_text_best_effort(url: str) -> str | None:
    """For optional metadata (e.g. .sha1 sidecars) where absence is normal,
    not an error. Returns None on any failure rather than raising."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode("utf-8").strip()
    except Exception:
        return None
