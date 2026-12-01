#!/usr/bin/env python3
"""Check that a release tag and the npm package version match __version__.py.

The version source of truth is insurance_product_data_sp/__version__.py.
npm/package.json must already be in lockstep in the checkout (the npm
generator can rewrite it, but a release should not rely on that). A tag,
when given, must be exactly ``v`` plus that version (for example ``v0.1.0``).

Prints ``version=<pep440>`` to stdout for GitHub Actions outputs. All
human-readable messages go to stderr.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

VERSION_ASSIGNMENT = re.compile(r'^__version__\s*=\s*"([^"]+)"\s*$', re.MULTILINE)
# A practical PEP 440 subset: 0.1.0, 0.1.0a1, 0.1.0rc1, 0.1.0.post1 — no spaces.
PEP440_ISH = re.compile(
    r"^(?:"
    r"[0-9]+(?:\.[0-9]+)*"
    r"(?:a[0-9]+|b[0-9]+|rc[0-9]+)?"
    r"(?:\.post[0-9]+)?"
    r"(?:\.dev[0-9]+)?"
    r")$"
)

REPO_ROOT = Path(__file__).resolve().parents[2]
VERSION_PATH = Path("insurance_product_data_sp") / "__version__.py"
PACKAGE_JSON_PATH = Path("npm") / "package.json"


class VersionError(Exception):
    """The checkout is not in a releasable version state."""


def read_python_version(repo_root: Path) -> str:
    """Return the version string declared in ``__version__.py``."""
    path = repo_root / VERSION_PATH
    if not path.is_file():
        raise VersionError(f"missing {path}")
    text = path.read_text(encoding="utf-8")
    matches = VERSION_ASSIGNMENT.findall(text)
    if len(matches) != 1:
        raise VersionError(f"{path} must assign __version__ exactly once as a double-quoted string")
    version = matches[0]
    if not PEP440_ISH.fullmatch(version):
        raise VersionError(f"unsupported version string in {path}: {version!r}")
    return version


def read_npm_version(repo_root: Path) -> str:
    """Return the version string declared in ``npm/package.json``."""
    path = repo_root / PACKAGE_JSON_PATH
    if not path.is_file():
        raise VersionError(f"missing {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise VersionError(f"{path} is not valid JSON: {exc}") from exc
    version = payload.get("version")
    if not isinstance(version, str) or not version:
        raise VersionError(f"{path} has no string version")
    return version


def expected_tag(version: str) -> str:
    """Return the git tag that should be pushed for ``version``."""
    return f"v{version}"


def check_release_version(repo_root: Path, tag: str | None = None) -> str:
    """Return the shared version, or raise VersionError if the checkout disagrees."""
    python_version = read_python_version(repo_root)
    npm_version = read_npm_version(repo_root)
    if npm_version != python_version:
        raise VersionError(
            f"{PACKAGE_JSON_PATH} version {npm_version!r} does not match {VERSION_PATH} {python_version!r}"
        )
    if tag is not None:
        expected = expected_tag(python_version)
        if tag != expected:
            raise VersionError(f"tag {tag!r} does not match {expected!r} (from {VERSION_PATH})")
    return python_version


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="repository root (default: inferred from this file)",
    )
    parser.add_argument(
        "--tag",
        default=None,
        help="git tag to verify, without refs/tags/ (for example v0.1.0)",
    )
    args = parser.parse_args(argv)
    repo_root = args.repo_root.resolve()
    try:
        version = check_release_version(repo_root, tag=args.tag)
    except VersionError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.tag:
        print(f"Tag {args.tag} matches Python and npm version {version}", file=sys.stderr)
    else:
        print(f"Python and npm versions match: {version}", file=sys.stderr)
    print(f"version={version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
