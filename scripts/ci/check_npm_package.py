#!/usr/bin/env python3
"""Validate the generated npm data package.

Checks that npm/dist exists, manifest hashes match the files on disk,
distributors are absent unless the manifest says otherwise, no forbidden
source documents slipped in, package.json is in lockstep with the Python
version, and `npm pack` stays under the gzip size budget.

It also validates the anonymous aggregates: every dataset is listed in the
manifest and in package.json ``exports``, rows hold only their model's
fields (never a natural-person field), and suppression is consistent with the
recorded threshold.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from insurance_product_data_sp import __version__
from scripts.lifecycle.build.build_aggregates import AGGREGATE_SPECS, FORBIDDEN_AGGREGATE_FIELDS
from scripts.lifecycle.build.build_npm import (
    DEFAULT_PACKAGE_DIR,
    FORBIDDEN_OUTPUT_NAMES,
    FORBIDDEN_OUTPUT_SUFFIXES,
    MAX_NPM_PACK_GZIP_BYTES,
    MIN_NPM_PACK_GZIP_BYTES,
    PACKAGE_NAME,
    posix_relative,
    sha256_bytes,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _error(message: str, errors: list[str]) -> None:
    errors.append(message)
    print(f"  FAIL: {message}")


def check_package_metadata(package_dir: Path, errors: list[str]) -> dict:
    """Validate package.json against the Python version and expected name."""
    path = package_dir / "package.json"
    if not path.is_file():
        _error(f"missing {path}", errors)
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("name") != PACKAGE_NAME:
        _error(f"package.json name is {payload.get('name')!r}, expected {PACKAGE_NAME!r}", errors)
    if payload.get("version") != __version__:
        _error(
            f"package.json version {payload.get('version')!r} does not match Python {__version__!r}",
            errors,
        )
    if payload.get("license") != "Apache-2.0":
        _error(f"package.json license is {payload.get('license')!r}, expected 'Apache-2.0'", errors)
    if payload.get("type") != "module":
        _error("package.json must set type=module", errors)
    if payload.get("sideEffects") is not False:
        _error("package.json must set sideEffects=false", errors)
    if payload.get("files") != ["dist"]:
        _error(f"package.json files must be ['dist'], got {payload.get('files')!r}", errors)
    return payload


def check_notice_and_license(package_dir: Path, dist_dir: Path, errors: list[str]) -> None:
    """Require NOTICE and LICENSE in the package dir and in dist, matching the repo root."""
    for name in ("LICENSE", "NOTICE"):
        root = REPO_ROOT / name
        packaged = package_dir / name
        generated = dist_dir / name
        if not packaged.is_file():
            _error(f"missing {packaged}", errors)
            continue
        if packaged.read_bytes() != root.read_bytes():
            _error(f"{packaged} does not match {root}", errors)
        if not generated.is_file():
            _error(f"missing {generated}", errors)
        elif generated.read_bytes() != root.read_bytes():
            _error(f"{generated} does not match {root}", errors)


def check_manifest(dist_dir: Path, errors: list[str]) -> dict:
    """Validate manifest.json against the files on disk."""
    manifest_path = dist_dir / "manifest.json"
    if not manifest_path.is_file():
        _error(f"missing {manifest_path}", errors)
        return {}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest.get("files") or {}
    on_disk = {posix_relative(path, dist_dir) for path in dist_dir.rglob("*") if path.is_file()}
    expected = set(files) | {"manifest.json"}
    missing = expected - on_disk
    extra = on_disk - expected
    if missing:
        _error(f"manifest lists files that are missing: {sorted(missing)}", errors)
    if extra:
        _error(f"dist contains files not listed in the manifest: {sorted(extra)}", errors)
    for relative, entry in files.items():
        path = dist_dir / relative
        if not path.is_file():
            continue
        data = path.read_bytes()
        if entry.get("bytes") != len(data):
            _error(f"{relative}: manifest bytes {entry.get('bytes')} != {len(data)}", errors)
        digest = sha256_bytes(data)
        if entry.get("sha256") != digest:
            _error(f"{relative}: manifest sha256 does not match the file", errors)
    return manifest


def check_forbidden_files(dist_dir: Path, errors: list[str]) -> None:
    """Reject source documents and run logs in the generated tree."""
    for path in dist_dir.rglob("*"):
        if not path.is_file():
            continue
        name = path.name
        if name in FORBIDDEN_OUTPUT_NAMES or name.endswith(FORBIDDEN_OUTPUT_SUFFIXES):
            _error(f"forbidden file in dist: {posix_relative(path, dist_dir)}", errors)


def check_distributor_policy(dist_dir: Path, manifest: dict, errors: list[str]) -> None:
    """Distributors must be absent unless the manifest records an include mode."""
    include = manifest.get("include_distributors", "none")
    present = (dist_dir / "distributors.json").is_file()
    count = (manifest.get("counts") or {}).get("distributors", 0)
    if include == "none":
        if present:
            _error("distributors.json is present but include_distributors is none", errors)
        if count:
            _error(f"manifest counts.distributors is {count}, expected 0", errors)
        return
    if not present:
        _error(f"distributors.json is missing but include_distributors is {include!r}", errors)


def check_aggregates(dist_dir: Path, manifest: dict, package_json: dict, errors: list[str]) -> None:
    """Validate aggregate datasets: manifest records, exports, row fields and suppression."""
    records = manifest.get("aggregates") or {}
    expected = {spec.name for spec in AGGREGATE_SPECS}
    if set(records) != expected:
        _error(f"manifest aggregates {sorted(records)} != expected {sorted(expected)}", errors)
    exports = package_json.get("exports") or {}
    files = manifest.get("files") or {}
    for spec in AGGREGATE_SPECS:
        if spec.export_key not in exports:
            _error(f"package.json exports is missing {spec.export_key}", errors)
        record = records.get(spec.name)
        path = dist_dir / spec.relative_path
        if record is None or not path.is_file():
            _error(f"{spec.relative_path}: missing file or manifest record", errors)
            continue
        entry = files.get(spec.relative_path) or {}
        if record.get("sha256") != entry.get("sha256") or record.get("bytes") != entry.get("bytes"):
            _error(f"{spec.relative_path}: aggregate record disagrees with the files entry", errors)
        rows = json.loads(path.read_text(encoding="utf-8"))
        threshold = record.get("suppression_threshold")
        allowed = set(spec.model.model_fields)
        forbidden = allowed & FORBIDDEN_AGGREGATE_FIELDS
        if forbidden:
            _error(f"{spec.name}: model declares forbidden fields {sorted(forbidden)}", errors)
        suppressed = 0
        for row in rows:
            if set(row) != allowed:
                _error(f"{spec.name}: row keys {sorted(row)} != model fields {sorted(allowed)}", errors)
                break
        if spec.distributor_derived:
            if not isinstance(threshold, int) or threshold < 1:
                _error(
                    f"{spec.name}: distributor dataset needs an integer suppression_threshold, got {threshold!r}",
                    errors,
                )
                continue
            for row in rows:
                count, flagged = row.get("count"), row.get("suppressed")
                if flagged:
                    suppressed += 1
                    if count is not None:
                        _error(f"{spec.name}: suppressed row still carries a count", errors)
                        break
                elif not isinstance(count, int) or count < threshold:
                    _error(f"{spec.name}: unsuppressed row with count {count!r} below threshold {threshold}", errors)
                    break
        elif threshold is not None:
            _error(f"{spec.name}: insurer dataset must not record a suppression threshold", errors)
        if record.get("rows") != len(rows) or record.get("suppressed_rows") != suppressed:
            _error(f"{spec.name}: manifest rows/suppressed_rows do not match the file", errors)
        if record.get("unmapped_province_values"):
            _error(
                f"{spec.name}: unmapped province spellings {record['unmapped_province_values']}; "
                "extend scripts/constants/provinces.py",
                errors,
            )


def check_required_payload(dist_dir: Path, errors: list[str]) -> None:
    """The default payload files must exist and be non-empty."""
    required = (
        "companies.json",
        "companies.slim.json",
        "branches.json",
        "products.json",
        "products/index.json",
        "types/index.d.ts",
        "types/schema.json",
        "index.js",
        "index.d.ts",
        "manifest.json",
    )
    for relative in required:
        path = dist_dir / relative
        if not path.is_file() or path.stat().st_size == 0:
            _error(f"missing or empty {relative}", errors)


def npm_pack_size(package_dir: Path, errors: list[str]) -> int | None:
    """Run `npm pack` in a temp dir and return the tarball size in bytes."""
    if not (package_dir / "package.json").is_file():
        return None
    with tempfile.TemporaryDirectory() as tmp:
        try:
            result = subprocess.run(
                ["npm", "pack", "--pack-destination", tmp],
                cwd=package_dir,
                check=True,
                capture_output=True,
                text=True,
            )
        except FileNotFoundError:
            _error("npm is not installed; cannot pack the package or enforce the size budget", errors)
            return None
        except subprocess.CalledProcessError as exc:
            _error(f"npm pack failed: {exc.stderr or exc.stdout}", errors)
            return None
        tarballs = list(Path(tmp).glob("*.tgz"))
        if len(tarballs) != 1:
            _error(f"npm pack produced {len(tarballs)} tarballs; expected 1. stdout={result.stdout!r}", errors)
            return None
        size = tarballs[0].stat().st_size
        print(f"  npm pack tarball: {tarballs[0].name} ({size} bytes gzip)")
        if size > MAX_NPM_PACK_GZIP_BYTES:
            _error(
                f"npm pack tarball is {size} bytes, over the {MAX_NPM_PACK_GZIP_BYTES} byte gzip budget",
                errors,
            )
        if size < MIN_NPM_PACK_GZIP_BYTES:
            _error(
                f"npm pack tarball is {size} bytes, under the {MIN_NPM_PACK_GZIP_BYTES} byte minimum "
                "(the payload may be incomplete)",
                errors,
            )
        return size


def main(argv: list[str] | None = None) -> int:
    """Run all npm package checks."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-dir", type=Path, default=DEFAULT_PACKAGE_DIR)
    parser.add_argument(
        "--skip-pack",
        action="store_true",
        help="Skip npm pack and the gzip size budget (for unit tests without Node).",
    )
    args = parser.parse_args(argv)
    package_dir = args.package_dir.resolve()
    dist_dir = package_dir / "dist"
    print(f"Checking npm package in {package_dir}")
    errors: list[str] = []
    if not dist_dir.is_dir():
        _error(
            f"missing {dist_dir}. Generate it with: uv run python -m scripts.lifecycle.build.build_npm",
            errors,
        )
        print("npm package check FAILED")
        return 1
    package_json = check_package_metadata(package_dir, errors)
    check_notice_and_license(package_dir, dist_dir, errors)
    manifest = check_manifest(dist_dir, errors)
    check_forbidden_files(dist_dir, errors)
    check_distributor_policy(dist_dir, manifest, errors)
    check_aggregates(dist_dir, manifest, package_json, errors)
    check_required_payload(dist_dir, errors)
    if not args.skip_pack:
        npm_pack_size(package_dir, errors)
    if errors:
        print(f"npm package check FAILED with {len(errors)} error(s)")
        return 1
    print("npm package check PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
