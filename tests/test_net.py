import hashlib
import io
import os
import time
from unittest.mock import patch

import pytest

from modporter import ModPorterError
from modporter.net import IntegrityError, fetch_bytes


def _serve(data):
    return patch("urllib.request.urlopen", side_effect=lambda *a, **k: io.BytesIO(data))


def test_caches(tmp_path):
    path = tmp_path / "a" / "x"
    with _serve(b"one"):
        assert fetch_bytes("https://x", path) == b"one"
    with _serve(b"two"):
        assert fetch_bytes("https://x", path) == b"one"


def test_old_listing_is_refreshed_but_still_works_offline(tmp_path):
    path = tmp_path / "x"
    path.write_bytes(b"old")
    os.utime(path, (time.time() - 100, time.time() - 100))
    with patch("urllib.request.urlopen", side_effect=OSError("offline")):
        assert fetch_bytes("https://x", path, max_age=10) == b"old"
    with _serve(b"new"):
        assert fetch_bytes("https://x", path, max_age=10) == b"new"


def test_network_failure_is_a_readable_error(tmp_path):
    with patch("urllib.request.urlopen", side_effect=OSError("offline")):
        with pytest.raises(ModPorterError, match="offline"):
            fetch_bytes("https://x", tmp_path / "x")


@pytest.mark.parametrize("algorithm", ["sha1", "sha256"])
def test_bad_checksum_is_never_saved(tmp_path, algorithm):
    good = hashlib.new(algorithm, b"good").hexdigest()
    with _serve(b"evil"), pytest.raises(IntegrityError):
        fetch_bytes("https://x", tmp_path / "x", checksum=good)
    assert list(tmp_path.iterdir()) == []
    with _serve(b"good"):
        assert fetch_bytes("https://x", tmp_path / "x", checksum=good) == b"good"
