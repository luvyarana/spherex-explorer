import hashlib
from datetime import UTC, datetime
from http.client import IncompleteRead
from unittest.mock import Mock

import pytest

from spherex_reduction.archive import IncompleteDownload, validate_archive_url


@pytest.mark.parametrize(
    "url",
    [
        "http://irsa.ipac.caltech.edu/file.fits",
        "https://irsa.ipac.caltech.edu.example.com/file.fits",
        "https://irsa.ipac.caltech.edu@other.example/file.fits",
        "https://user@irsa.ipac.caltech.edu/file.fits",
        "https://irsa.ipac.caltech.edu:8080/file.fits",
    ],
)
def test_archive_rejects_disallowed_urls(url):
    with pytest.raises(ValueError):
        validate_archive_url(url)


def test_archive_accepts_irsa_https():
    validate_archive_url("https://irsa.ipac.caltech.edu/data/file.fits")


@pytest.mark.parametrize(
    ("declared", "data", "expected"),
    [
        ("4", b"fits", None),
        ("5", b"fits", "size limit"),
        (None, b"fits!", "size limit"),
        ("4", b"fit", "incomplete"),
    ],
)
def test_bounded_download(monkeypatch, tmp_path, declared, data, expected):
    from io import BytesIO
    from types import SimpleNamespace

    from spherex_reduction import archive

    response = BytesIO(data)
    response.headers = {} if declared is None else {"Content-Length": declared}
    opener = SimpleNamespace(open=lambda url, timeout: response)
    monkeypatch.setattr(archive, "build_opener", lambda handler: opener)
    destination = tmp_path / "product.fits"
    url = "https://irsa.ipac.caltech.edu/data/file.fits"

    if expected is None:
        manifest = archive.download_product(
            url, destination, source_id="obs1", release="dr1", max_bytes=4
        )
        assert destination.read_bytes() == data
        assert (manifest.source_id, manifest.release, manifest.source_url) == ("obs1", "dr1", url)
        assert manifest.size_bytes == len(data)
        assert manifest.sha256 == hashlib.sha256(data).hexdigest()
        assert datetime.fromisoformat(manifest.retrieved_at).tzinfo == UTC
    else:
        with pytest.raises(ValueError, match=expected):
            archive.download_product(
                url, destination, source_id="obs1", release="dr1", max_bytes=4, attempts=1
            )
        assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("status", "calls"), [(429, 3), (503, 3), (404, 1), (None, 3)])
def test_retry_budget(monkeypatch, tmp_path, status, calls):
    from urllib.error import HTTPError, URLError

    from spherex_reduction import archive

    url = "https://irsa.ipac.caltech.edu/data/file.fits"
    error = HTTPError(url, status, "", {}, None) if status else URLError(TimeoutError())
    download = Mock(side_effect=error)
    sleep = Mock()
    monkeypatch.setattr(archive, "_download_once", download)
    monkeypatch.setattr(archive.time, "sleep", sleep)
    with pytest.raises(URLError):
        archive.download_product(
            url, tmp_path / "product.fits", source_id="obs1", release="dr1", max_bytes=4
        )
    assert download.call_count == calls
    assert sleep.call_count == calls - 1


def test_redirect_is_refused():
    from urllib.error import HTTPError
    from urllib.request import Request

    from spherex_reduction.archive import _NoRedirect

    original = "https://irsa.ipac.caltech.edu/data/file.fits"
    with pytest.raises(HTTPError, match="Archive redirect refused") as error:
        _NoRedirect().redirect_request(
            Request(original), None, 302, "Found", {}, "https://other.example/file.fits"
        )
    assert error.value.url == original


@pytest.mark.parametrize(
    "failure",
    [
        IncompleteRead(b"partial"),
        ConnectionResetError(),
        IncompleteDownload(),
    ],
)
def test_interrupted_download_is_retried(monkeypatch, tmp_path, failure):
    from spherex_reduction import archive

    download = Mock(side_effect=[failure, (4, "checksum")])
    sleep = Mock()
    monkeypatch.setattr(archive, "_download_once", download)
    monkeypatch.setattr(archive.time, "sleep", sleep)
    archive.download_product(
        "https://irsa.ipac.caltech.edu/data/file.fits",
        tmp_path / "file.fits",
        source_id="obs1",
        release="dr1",
        max_bytes=4,
        attempts=2,
    )
    assert download.call_count == 2
    sleep.assert_called_once_with(1)
