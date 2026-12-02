"""Tests for scripts/ci/check_release_version.py."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.ci.check_release_version import (
    VersionError,
    check_release_version,
    expected_tag,
    main,
    read_python_version,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _write_checkout(root: Path, python_version: str, npm_version: str) -> Path:
    version_path = root / "insurance_product_data_sp" / "__version__.py"
    version_path.parent.mkdir(parents=True)
    version_path.write_text(f'"""Version."""\n\n__version__ = "{python_version}"\n', encoding="utf-8")
    package_dir = root / "npm"
    package_dir.mkdir()
    (package_dir / "package.json").write_text(
        json.dumps({"name": "@winzu/insurance-product-data-spain", "version": npm_version}),
        encoding="utf-8",
    )
    return root


def test_repo_versions_are_in_lockstep():
    # release-please bumps both files in the release PR, so do not hardcode a version.
    version = check_release_version(REPO_ROOT)
    assert version == read_python_version(REPO_ROOT)
    assert expected_tag(version) == f"v{version}"
    assert check_release_version(REPO_ROOT, tag=f"v{version}") == version


def test_matching_checkout_is_accepted(tmp_path: Path):
    root = _write_checkout(tmp_path, "1.2.3", "1.2.3")
    assert check_release_version(root) == "1.2.3"
    assert check_release_version(root, tag="v1.2.3") == "1.2.3"


def test_npm_mismatch_is_rejected(tmp_path: Path):
    root = _write_checkout(tmp_path, "1.2.3", "1.2.4")
    with pytest.raises(VersionError, match="does not match"):
        check_release_version(root)


def test_wrong_tag_is_rejected(tmp_path: Path):
    root = _write_checkout(tmp_path, "1.2.3", "1.2.3")
    with pytest.raises(VersionError, match="tag 'v1.2.4' does not match 'v1.2.3'"):
        check_release_version(root, tag="v1.2.4")


def test_tag_without_v_prefix_is_rejected(tmp_path: Path):
    root = _write_checkout(tmp_path, "1.2.3", "1.2.3")
    with pytest.raises(VersionError, match="tag '1.2.3' does not match 'v1.2.3'"):
        check_release_version(root, tag="1.2.3")


def test_invalid_python_version_is_rejected(tmp_path: Path):
    root = _write_checkout(tmp_path, "not-a-version", "not-a-version")
    with pytest.raises(VersionError, match="unsupported version string"):
        read_python_version(root)


def test_main_writes_github_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    root = _write_checkout(tmp_path, "0.2.0rc1", "0.2.0rc1")
    assert main(["--repo-root", str(root), "--tag", "v0.2.0rc1"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "version=0.2.0rc1\n"
    assert "v0.2.0rc1" in captured.err


def test_main_returns_error_on_mismatch(tmp_path: Path):
    root = _write_checkout(tmp_path, "1.0.0", "1.0.1")
    assert main(["--repo-root", str(root)]) == 1
