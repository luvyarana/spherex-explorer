"""Download public SPHEREx products listed by the IRSA archive."""

from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

IRSA_HOST = "irsa.ipac.caltech.edu"


def validate_archive_url(url: str) -> None:
    """Require HTTPS to the IRSA archive, without URL credentials."""
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != IRSA_HOST
        or parsed.port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("Expected an HTTPS URL on the IRSA archive.")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, "Archive redirect refused", headers, fp)


def download_product(url: str, destination: Path, *, max_bytes: int, timeout: float = 30) -> None:
    """Download to a temporary sibling and publish only a complete product."""
    validate_archive_url(url)
    if max_bytes <= 0 or timeout <= 0:
        raise ValueError("The size limit and timeout must be positive.")
    opener = build_opener(_NoRedirect())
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
                if received == 0 or (declared is not None and received != int(declared)):
                    raise ValueError("Archive product is empty or incomplete.")
        temporary_path.replace(destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
