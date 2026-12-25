"""What the images download at build time is pinned, and a bad download fails the build."""

import re
from pathlib import Path

TESTS = Path(__file__).parent


def _instructions(name):
    """The instructions of a Dockerfile, without comments, one per line."""
    source = (TESTS / name).read_text()
    return re.sub(r"(?m)^\s*#.*\n", "", source).replace("\\\n", " ").splitlines()


def test_base_images_are_pinned_by_digest():
    for name in ("Dockerfile", "Dockerfile.wordpress"):
        images = [line for line in _instructions(name) if line.startswith("FROM ")]
        assert images and all(re.search(r"@sha256:[0-9a-f]{64}", line) for line in images), images


def test_every_download_fails_on_an_error_status_and_is_checksummed():
    """Without --fail, curl saves the error page of a server as the file and exits 0."""
    downloads = [line for line in _instructions("Dockerfile.wordpress") if "curl " in line]
    assert downloads
    for line in downloads:
        assert "--fail " in line and "sha256sum --check" in line, line


def test_python_packages_are_locked_by_hash():
    requirements = (TESTS / "requirements.txt").read_text().replace("\\\n", " ")
    packages = [line for line in requirements.splitlines() if line and not line.startswith("#")]
    assert packages and all("==" in line and "--hash=sha256:" in line for line in packages), packages
    assert any("--require-hashes" in line for line in _instructions("Dockerfile"))
