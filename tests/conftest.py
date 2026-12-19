"""Shared test setup."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "daemon"))


@pytest.fixture(autouse=True)
def own_verified_record(tmp_path, monkeypatch):
    """No test reads or writes the real ~/.cache/speakup/verified.json."""
    try:
        import speakup as speakd
    except ImportError:              # tests that don't need the reader (no numpy here)
        return
    monkeypatch.setattr(speakd, "VERIFIED", tmp_path / "verified-record" / "verified.json")
