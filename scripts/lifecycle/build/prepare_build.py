"""Prepare for package build by ensuring database exists.

This script checks if the database exists and has the current schema, and rebuilds it if not.
The hatch hook in ``scripts/lifecycle/build/hatch_build.py`` now does the same during
``uv build``, so this script is optional for package builds. It is still
useful before editable installs and local tests, which do not run the hook.
"""

from __future__ import annotations

import sys

from scripts.config import PACKAGE_DATA_PATH
from scripts.lifecycle.build.build_db import build_database
from scripts.lifecycle.build.hatch_build import db_is_complete, missing_schema_columns


def main() -> int:
    """Check database exists and has the current schema, rebuild if not."""
    db_path = PACKAGE_DATA_PATH / "insurance.db"

    if db_is_complete(db_path):
        print(f"âœ“ Database exists: {db_path}")
        print(f"  Size: {db_path.stat().st_size / 1024 / 1024:.1f}MB")
    else:
        if not db_path.exists():
            reason = "not found"
        else:
            missing = missing_schema_columns(db_path)
            reason = "schema outdated" if missing else "too small"
        print(f"Database {reason}. Building from JSONL sources...")
        try:
            built_path = build_database()
            print(f"âœ“ Database built successfully: {built_path}")
            print(f"  Size: {built_path.stat().st_size / 1024 / 1024:.1f}MB")
        except Exception as e:
            print(f"âœ— Failed to build database: {e}", file=sys.stderr)
            return 1

    print("\nReady to build package. Run:")
    print("  uv build")
    return 0


if __name__ == "__main__":
    sys.exit(main())
