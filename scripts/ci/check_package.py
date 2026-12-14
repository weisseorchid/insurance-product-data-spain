#!/usr/bin/env python3
"""Validate package build: wheel contains DB, install works, data counts OK."""

from __future__ import annotations

import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

from scripts.lifecycle.build.hatch_build import missing_schema_columns

# Thresholds (not exact counts)
MIN_COMPANIES = 1000
MIN_DISTRIBUTORS = 50000
MIN_DB_BYTES = 10 * 1024 * 1024
MIN_WHEEL_BYTES = 1 * 1024 * 1024
PIPELINE_PACKAGES = ("markitdown", "google.genai", "mistralai", "requests", "bs4", "loguru")


def check_wheel_contains_db(wheel_path: Path) -> tuple[bool, str]:
    """Check if wheel contains the database file and is large enough."""
    try:
        wheel_size = wheel_path.stat().st_size
        if wheel_size < MIN_WHEEL_BYTES:
            return (
                False,
                f"Wheel file is too small: {wheel_size} bytes "
                f"(expected at least {MIN_WHEEL_BYTES} bytes; an empty wheel is ~23 KB)",
            )

        with zipfile.ZipFile(wheel_path) as zf:
            files = zf.namelist()
            db_files = [f for f in files if "insurance.db" in f and f.endswith(".db")]

            if not db_files:
                return False, "Wheel does not contain insurance.db"

            # Check size
            db_file = db_files[0]
            info = zf.getinfo(db_file)
            size_mb = info.file_size / (1024 * 1024)

            if info.file_size < MIN_DB_BYTES:
                return False, f"Database in wheel is too small: {size_mb:.1f} MB (expected ~50+ MB)"

            return True, f"Found {db_file} ({size_mb:.1f} MB); wheel is {wheel_size / (1024 * 1024):.2f} MB"

    except Exception as e:
        return False, f"Error checking wheel: {e}"


def check_wheel_db_schema(wheel_path: Path) -> tuple[bool, str]:
    """Check that the bundled database has the promoted search columns."""
    try:
        with zipfile.ZipFile(wheel_path) as zf, tempfile.TemporaryDirectory() as tmpdir:
            db_files = [f for f in zf.namelist() if "insurance.db" in f and f.endswith(".db")]
            if not db_files:
                return False, "Wheel does not contain insurance.db"
            extracted = Path(tmpdir) / "insurance.db"
            extracted.write_bytes(zf.read(db_files[0]))
            missing = missing_schema_columns(extracted)
            if missing:
                details = "; ".join(
                    f"{table} missing {', '.join(sorted(columns))}" for table, columns in sorted(missing.items())
                )
                return False, f"Database schema in wheel is outdated: {details}"
            return True, "Database schema includes the promoted search columns"
    except Exception as e:
        return False, f"Error checking database schema in wheel: {e}"


def check_wheel_contains_notice(wheel_path: Path) -> tuple[bool, str]:
    """Check that NOTICE is shipped in the wheel."""
    try:
        with zipfile.ZipFile(wheel_path) as zf:
            notices = [f for f in zf.namelist() if f.endswith("NOTICE") or f.endswith("NOTICE.txt")]
            if not notices:
                return False, "Wheel does not contain NOTICE"
            return True, f"Found {notices[0]}"
    except Exception as e:
        return False, f"Error checking NOTICE in wheel: {e}"


def check_wheel_requires_only_core(wheel_path: Path) -> tuple[bool, str]:
    """Check METADATA Requires-Dist does not pull in pipeline-only packages."""
    try:
        with zipfile.ZipFile(wheel_path) as zf:
            metadata_files = [f for f in zf.namelist() if f.endswith(".dist-info/METADATA")]
            if not metadata_files:
                return False, "Wheel has no METADATA file"
            metadata = zf.read(metadata_files[0]).decode("utf-8")

        forbidden = []
        for line in metadata.splitlines():
            if not line.startswith("Requires-Dist:"):
                continue
            # Extra-only requirements (e.g. extra == 'pipeline') are allowed.
            if "; extra" in line or ";extra" in line:
                continue
            lower = line.lower()
            for name in (
                "markitdown",
                "google-genai",
                "mistralai",
                "requests",
                "beautifulsoup4",
                "loguru",
                "python-dotenv",
            ):
                if name in lower:
                    forbidden.append(line)
                    break

        urls_ok = "github.com/weisseorchid/insurance-product-data-spain" in metadata
        urls_wrong = "insurance-product-data-SP" in metadata
        if forbidden:
            return False, "Wheel METADATA has pipeline packages as core requires: " + "; ".join(forbidden)
        if urls_wrong or not urls_ok:
            return False, "Wheel METADATA project URLs do not point at insurance-product-data-spain"
        return True, "Core Requires-Dist are library-only; project URLs point at the real repo"
    except Exception as e:
        return False, f"Error checking wheel METADATA: {e}"


def check_sdist(sdist_path: Path) -> tuple[bool, str]:
    """Check sdist has product sources and NOTICE, and does not ship runs.jsonl."""
    try:
        with tarfile.open(sdist_path, "r:gz") as tf:
            names = tf.getnames()

        has_companies = any(n.endswith("data/insurance_companies.jsonl") for n in names)
        has_distributors = any(n.endswith("data/insurance_distributors.jsonl") for n in names)
        has_branches = any(n.endswith("data/insurance_branches.jsonl") for n in names)
        has_products = any("data/products_by_insurance_company/" in n and n.endswith("index.json") for n in names)
        has_notice = any(n.endswith("/NOTICE") or n.endswith("NOTICE") for n in names)
        has_hook = any(n.endswith("scripts/lifecycle/build/hatch_build.py") for n in names)
        has_runs = any(n.endswith("data/runs.jsonl") or n.endswith("/runs.jsonl") for n in names)
        has_db = any(n.endswith("insurance.db") for n in names)

        problems = []
        if not has_companies or not has_distributors or not has_branches:
            problems.append("missing top-level JSONL sources")
        if not has_products:
            problems.append("missing data/products_by_insurance_company tree")
        if not has_notice:
            problems.append("missing NOTICE")
        if not has_hook:
            problems.append("missing scripts/lifecycle/build/hatch_build.py")
        if has_runs:
            problems.append("contains data/runs.jsonl (should be excluded)")
        if has_db:
            problems.append("contains insurance.db (sdist should rebuild it)")

        if problems:
            return False, "sdist issues: " + "; ".join(problems)
        return True, f"sdist sources, product tree, hook, and NOTICE present ({sdist_path.name})"
    except Exception as e:
        return False, f"Error checking sdist: {e}"


def test_install_and_counts(wheel_path: Path) -> tuple[bool, str, dict]:
    """Install wheel in temp venv and check data counts without pipeline extras."""
    with tempfile.TemporaryDirectory() as tmpdir:
        venv_path = Path(tmpdir) / "test-venv"

        try:
            # Create venv
            subprocess.run(
                ["uv", "venv", str(venv_path)],
                check=True,
                capture_output=True,
            )

            # Install wheel
            subprocess.run(
                ["uv", "pip", "install", "--python", str(venv_path / "bin" / "python"), str(wheel_path)],
                check=True,
                capture_output=True,
            )

            # Test import and counts, and assert pipeline extras were not pulled in.
            pipeline_literal = repr(PIPELINE_PACKAGES)
            test_script = (
                "import importlib.util\n"
                "from insurance_product_data_sp import companies, distributors, branches, products\n"
                f"pipeline = {pipeline_literal}\n"
                "def _present(name):\n"
                "    try:\n"
                "        return importlib.util.find_spec(name) is not None\n"
                "    except ModuleNotFoundError:\n"
                "        return False\n"
                "leaked = [name for name in pipeline if _present(name)]\n"
                "if leaked:\n"
                '    raise SystemExit("pipeline packages installed in core venv: " + ",".join(leaked))\n'
                "print(f'{len(companies)},{len(distributors)},{len(branches)},{len(products)}')\n"
            )

            # -I and a cwd outside the repo keep the checkout off sys.path,
            # otherwise `import insurance_product_data_sp` loads the source tree
            # (which has no bundled database in CI) instead of the installed wheel.
            result = subprocess.run(
                [str(venv_path / "bin" / "python"), "-I", "-c", test_script],
                check=True,
                capture_output=True,
                text=True,
                cwd=tmpdir,
            )

            counts = result.stdout.strip().split(",")
            companies = int(counts[0])
            distributors = int(counts[1])
            branches = int(counts[2])
            products = int(counts[3])

            counts_dict = {
                "companies": companies,
                "distributors": distributors,
                "branches": branches,
                "products": products,
            }

            # Validate counts
            if companies < MIN_COMPANIES:
                return False, f"Companies count too low: {companies} < {MIN_COMPANIES}", counts_dict

            if distributors < MIN_DISTRIBUTORS:
                return False, f"Distributors count too low: {distributors} < {MIN_DISTRIBUTORS}", counts_dict

            return True, "Package install and data counts OK (no pipeline extras)", counts_dict

        except subprocess.CalledProcessError as e:
            err = e.stderr if e.stderr else str(e)
            if isinstance(err, bytes):
                err = err.decode("utf-8", errors="replace")
            return False, f"Installation or test failed: {err}", {}
        except Exception as e:
            return False, f"Error during test: {e}", {}


def main() -> int:
    """Run package validation."""
    print("ðŸ” Checking package build...")
    print()

    repo_root = Path(__file__).parent.parent.parent
    dist_dir = repo_root / "dist"

    # Find wheel file
    wheel_files = list(dist_dir.glob("*.whl"))
    if not wheel_files:
        print("âŒ No wheel file found in dist/")
        print("   Run: uv build")
        return 1

    wheel_path = wheel_files[0]
    print(f"Found wheel: {wheel_path.name}")
    print()

    checks = [
        ("Checking wheel contains database...", check_wheel_contains_db),
        ("Checking database schema in wheel...", check_wheel_db_schema),
        ("Checking wheel contains NOTICE...", check_wheel_contains_notice),
        ("Checking wheel METADATA...", check_wheel_requires_only_core),
    ]
    for label, fn in checks:
        print(label)
        ok, message = fn(wheel_path)
        print(f"  {'âœ…' if ok else 'âŒ'} {message}")
        if not ok:
            return 1
        print()

    sdist_files = list(dist_dir.glob("*.tar.gz"))
    if sdist_files:
        print("Checking sdist contents...")
        ok, message = check_sdist(sdist_files[0])
        print(f"  {'âœ…' if ok else 'âŒ'} {message}")
        if not ok:
            return 1
        print()
    else:
        print("âš ï¸  No sdist in dist/; skipped sdist checks (run `uv build` to produce one)")
        print()

    # Test installation and counts
    print("Testing installation in clean venv...")
    success, message, counts = test_install_and_counts(wheel_path)

    if success:
        print(f"  âœ… {message}")
        print(f"     Companies: {counts['companies']}")
        print(f"     Distributors: {counts['distributors']}")
        print(f"     Branches: {counts['branches']}")
        print(f"     Products: {counts['products']}")
    else:
        print(f"  âŒ {message}")
        if counts:
            print(f"     Got: Companies={counts.get('companies')}, Distributors={counts.get('distributors')}")
        return 1
    print()

    print("âœ… Package validation PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
