"""Download public SPHEREx products listed by the IRSA archive."""

import hashlib
import math
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from http.client import IncompleteRead
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

IRSA_HOST = "irsa.ipac.caltech.edu"


def validate_archive_url(url: str) -> None:
    """Require HTTPS to the IRSA archive, without credentials, query or fragment."""
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != IRSA_HOST
        or parsed.port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Expected an HTTPS URL on the IRSA archive.")


class IncompleteDownload(ValueError):
    """The archive response ended before the product was complete."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, "Archive redirect refused", headers, fp)


@dataclass(frozen=True)
class IngestManifest:
    """Provenance for a successfully retrieved archive product."""

    archive_id: str
    data_release: str
    local_path: Path
    source_url: str
    retrieved_at: str
    size_bytes: int
    sha256: str


def archive_product_identity(url: str) -> tuple[str, str]:
    """Validate a Level 2 product URL and return its release and archive ID."""
    validate_archive_url(url)
    path = urlsplit(url).path
    product = re.fullmatch(
        r"/ibe/data/spherex/([a-z0-9_-]+)/level2/(?:[A-Za-z0-9_-]+/)*"
        r"(level2_[A-Za-z0-9_-]+)\.fits",
        path,
    )
    if product is None:
        raise ValueError("Expected an IRSA SPHEREx Level 2 FITS product path.")
    return product[1], product[2]


def download_product(
    url: str,
    destination: Path,
    *,
    max_bytes: int,
    timeout: float = 30,
    attempts: int = 3,
) -> IngestManifest:
    """Download a complete product, retrying transient failures within a fixed budget."""
    data_release, archive_id = archive_product_identity(url)
    if max_bytes <= 0 or not math.isfinite(timeout) or timeout <= 0 or attempts < 1:
        raise ValueError("The size limit, timeout and attempt count must be positive.")
    for attempt in range(attempts):
        try:
            received, sha256 = _download_once(url, destination, max_bytes, timeout)
            return IngestManifest(
                archive_id,
                data_release,
                destination,
                url,
                datetime.now(UTC).isoformat(),
                received,
                sha256,
            )
        except HTTPError as error:
            if error.code not in {429, 500, 502, 503, 504} or attempt == attempts - 1:
                raise
            error.close()
        except URLError as error:
            if (
                not isinstance(error.reason, (TimeoutError, ConnectionError))
                or attempt == attempts - 1
            ):
                raise
        except (TimeoutError, ConnectionError, IncompleteRead, IncompleteDownload):
            if attempt == attempts - 1:
                raise
        time.sleep(2 ** min(attempt, 3))


def _download_once(url: str, destination: Path, max_bytes: int, timeout: float) -> tuple[int, str]:
    opener = build_opener(_NoRedirect())
    checksum = hashlib.sha256()
    temporary_path = None
    try:
        with opener.open(url, timeout=timeout) as response:
            declared = response.headers.get("Content-Length")
            if declared is not None and int(declared) > max_bytes:
                raise ValueError("Archive product exceeds the size limit.")
            with NamedTemporaryFile(dir=destination.parent, delete=False) as output:
                temporary_path = Path(output.name)
                received = 0
                while chunk := response.read(min(65536, max_bytes - received + 1)):
                    received += len(chunk)
                    if received > max_bytes:
                        raise ValueError("Archive product exceeds the size limit.")
                    output.write(chunk)
                    checksum.update(chunk)
                if received == 0 or (declared is not None and received != int(declared)):
                    raise IncompleteDownload("Archive product is empty or incomplete.")
        with temporary_path.open("rb") as downloaded:
            card = downloaded.read(80)
        if len(card) != 80 or not card.startswith(b"SIMPLE  = ") or card[29:30] != b"T":
            raise ValueError("Archive product does not start with a valid FITS SIMPLE card.")
        temporary_path.replace(destination)
        return received, checksum.hexdigest()
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
