"""Tests for Task 40 demonstration manifest and checksum verification."""

import hashlib
import json

import pytest

pytest.importorskip("httpx")  # the demo runner calls the API, an optional dependency

from scripts.run_classical_v1_demo import verify_manifest_files  # noqa: E402


def test_verify_manifest_files_checks_sha256(tmp_path):
    payload = b"sample-fits-bytes"
    sha = hashlib.sha256(payload).hexdigest()
    fits_file = tmp_path / "sample.fits"
    fits_file.write_bytes(payload)

    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "exposures": [
                    {
                        "archive_id": "2025W31_1A_0538_4",
                        "filename": "sample.fits",
                        "sha256": sha,
                    }
                ]
            }
        )
    )
    verified = verify_manifest_files(manifest, tmp_path)
    assert len(verified) == 1
    assert verified[0][1] == fits_file

    fits_file.write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        verify_manifest_files(manifest, tmp_path)
