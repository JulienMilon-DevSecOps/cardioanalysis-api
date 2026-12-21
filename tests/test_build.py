"""The Docker image is built with the tools of the CI, and ships without pip."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = (ROOT / "build" / "Dockerfile").read_text(encoding="utf-8")
CI = (ROOT / ".gitlab-ci.yml").read_text(encoding="utf-8")


def _one(pattern: str, text: str) -> str:
    found = re.findall(pattern, text, flags=re.MULTILINE)
    assert len(found) == 1, found
    return found[0]


def test_same_uv_as_the_ci() -> None:
    """The image installs the project with the uv that tested it."""
    image = _one(r"^ARG UV_VERSION=(\S+)$", DOCKERFILE)
    ci = _one(r"^\s+UV_VERSION:\s*\"?([^\"\s]+)\"?\s*$", CI)

    assert image == ci


def test_uv_from_its_image() -> None:
    """The uv binary comes from its official image, at that version."""
    assert "FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv" in DOCKERFILE
    assert "COPY --from=uv /uv " in DOCKERFILE


def test_no_pip_install() -> None:
    """No step installs anything with pip."""
    assert not re.search(r"\bpip3?\s+install\b", DOCKERFILE)


def test_pip_removed_from_the_final_image() -> None:
    """The last stage removes pip and the copy kept by ensurepip."""
    final = DOCKERFILE.rsplit("\nFROM ", 1)[1]

    assert "pip uninstall --yes" in final
    assert "ensurepip/_bundled" in final


def test_no_server_header() -> None:
    """The image starts uvicorn without its server header."""
    command = _one(r"^CMD \[(.+)\]$", DOCKERFILE)

    assert '"--no-server-header"' in command
