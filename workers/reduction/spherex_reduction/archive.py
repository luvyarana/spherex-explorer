"""Download public SPHEREx products listed by the IRSA archive."""

from urllib.parse import urlsplit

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
