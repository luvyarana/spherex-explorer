import pytest

from spherex_reduction.archive import validate_archive_url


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
