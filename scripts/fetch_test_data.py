"""Download the public SPHEREx products used by the real-data tests.

Usage: ``python scripts/fetch_test_data.py DIRECTORY``. Files already there
with the expected SHA-256 are kept. Each download goes through the project's
own archive client (HTTPS to IRSA only, size limit, atomic write), and a
file whose hash differs from the pinned one is deleted and reported.

Then set, for example::

    SPHEREX_SAMPLE_FITS=DIRECTORY/level2_2025W17_4B_0001_1D2_spx_l2b-v20-2025-240.fits
    SPHEREX_SAMPLE_FITS_2=DIRECTORY/level2_2025W17_4B_0001_2D2_spx_l2b-v20-2025-240.fits
    SPHEREX_OPHELIA_DR1_FITS=DIRECTORY/level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225.fits
    SPHEREX_OPHELIA_DR1_DIR=DIRECTORY

On macOS, uv's Python has no trusted root certificates, so IRSA fails with
CERTIFICATE_VERIFY_FAILED. Export the system roots once and point Python at them::

    security find-certificate -a -p \
        /System/Library/Keychains/SystemRootCertificates.keychain > ~/.spherex-roots.pem
    export SSL_CERT_FILE=~/.spherex-roots.pem
"""

import hashlib
import sys
from pathlib import Path

from spherex_reduction.archive import download_product

IRSA = "https://irsa.ipac.caltech.edu/ibe/data/spherex"
# name -> (archive path, SHA-256)
FILES = {
    "level2_2025W17_4B_0001_1D2_spx_l2b-v20-2025-240.fits": (
        "qr2/level2/2025W17_4B/l2b-v20-2025-240/2",
        "8b58114775e5f853dd3104cb98b399ac49f3c34cfc87d4e9348a86bb6ff554db",
    ),
    "level2_2025W17_4B_0001_2D2_spx_l2b-v20-2025-240.fits": (
        "qr2/level2/2025W17_4B/l2b-v20-2025-240/2",
        "093e12463ea3383382b340de65e33fe509422635cff3d8c730e468670ca200e2",
    ),
    # the DR1 Ophelia pair: July 30 (masked at Ophelia) and August 3, detector 2
    "level2_2025W31_1A_0538_4D2_spx_l2b-v27-2026-222.fits": (
        "dr1/level2/2025W31_1A/l2b-v27-2026-222/2",
        "13989edb5d549bbceb85f5b88aa2082ee7039e3ae856586170f91fb69095e840",
    ),
    "level2_2025W31_2A_0552_1D2_spx_l2b-v27-2026-225.fits": (
        "dr1/level2/2025W31_2A/l2b-v27-2026-225/2",
        "42583d0efe95e50e62e305eabc9c99c2f6abedb7dde5b389274a5de7104a6916",
    ),
}
MAX_BYTES = 100_000_000


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def main(directory: str) -> None:
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    for name, (folder, expected) in FILES.items():
        path = out / name
        if path.is_file() and sha256(path) == expected:
            print(f"kept {name}")
            continue
        manifest = download_product(f"{IRSA}/{folder}/{name}", path, max_bytes=MAX_BYTES)
        if manifest.sha256 != expected:
            path.unlink(missing_ok=True)
            raise SystemExit(f"{name}: SHA-256 {manifest.sha256} is not the pinned {expected}")
        print(f"downloaded {name} ({manifest.size_bytes} bytes)")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: fetch_test_data.py DIRECTORY")
    main(sys.argv[1])
