"""Guard the release-please setup so a release PR keeps the versions in lockstep."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.ci.check_release_version import read_npm_version, read_python_version

REPO_ROOT = Path(__file__).resolve().parents[1]


def _config() -> dict:
    return json.loads((REPO_ROOT / "release-please-config.json").read_text(encoding="utf-8"))


def test_manifest_matches_package_versions():
    manifest = json.loads((REPO_ROOT / ".release-please-manifest.json").read_text(encoding="utf-8"))
    assert manifest == {".": read_python_version(REPO_ROOT)}
    assert read_npm_version(REPO_ROOT) == manifest["."]


def test_root_package_tags_are_vx_y_z():
    package = _config()["packages"]["."]
    assert package["include-v-in-tag"] is True
    assert package["include-component-in-tag"] is False


def test_release_please_updates_both_version_files():
    package = _config()["packages"]["."]
    extra = package["extra-files"]
    assert "insurance_product_data_sp/__version__.py" in extra
    assert {"type": "json", "path": "npm/package.json", "jsonpath": "$.version"} in extra


def test_version_file_has_release_please_markers():
    text = (REPO_ROOT / "insurance_product_data_sp" / "__version__.py").read_text(encoding="utf-8")
    start = text.index("x-release-please-start-version")
    assignment = text.index("__version__ =")
    end = text.index("x-release-please-end")
    assert start < assignment < end
