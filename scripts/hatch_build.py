"""Hatchling build hook: refuse to ship a wheel without a complete database.

Plain ``uv build`` builds the sdist first and then the wheel from that sdist.
The SQLite database is gitignored and is not included in the sdist (it is a
50+ MB binary rebuilt from JSONL). Without this hook, the wheel built from
the sdist is a ~23 KB code-only artefact, and ``pip install`` fails with
``DatabaseNotFoundError``.

The hook runs only for wheel builds (not sdists, not editable installs). If
``insurance.db`` is missing or smaller than ``MIN_DB_BYTES``, it rebuilds the
database from the JSONL sources and the product tree, which are included in
the sdist. If a complete database still cannot be produced, the build fails.
``uv build`` and ``uv build --wheel`` therefore either produce a correct
wheel or fail loudly.

Editable installs do not run this hook; from a checkout run
``python -m scripts.build_db`` before importing the stores.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

try:
    from hatchling.builders.hooks.plugin.interface import BuildHookInterface
except ImportError:  # pragma: no cover - hatchling is present in the build env
    BuildHookInterface = object  # type: ignore[assignment,misc]

MIN_DB_BYTES = 10 * 1024 * 1024
DB_RELATIVE = Path("insurance_product_data_sp") / "data" / "insurance.db"


class CustomBuildHook(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if self.target_name != "wheel" or version == "editable":
            return

        root = Path(self.root)
        db_path = root / DB_RELATIVE
        if not db_is_complete(db_path):
            self.app.display_info("insurance.db missing or too small; building from JSONL sources...")
            build_database_from_sources(root)

        if not db_is_complete(db_path):
            size = db_path.stat().st_size if db_path.exists() else 0
            raise RuntimeError(
                f"Refusing to build a wheel without a complete database: {db_path} "
                f"is {size} bytes (minimum {MIN_DB_BYTES}). From a git checkout, "
                "run `uv run python -m scripts.build_db` and confirm that "
                "data/insurance_companies.jsonl, data/insurance_distributors.jsonl, "
                "data/insurance_branches.jsonl, and data/products_by_insurance_company/ "
                "are present."
            )

        self.app.display_info(f"Including {db_path} ({db_path.stat().st_size} bytes)")


def db_is_complete(db_path: Path) -> bool:
    """Return True if the database file exists and is large enough to ship."""
    return db_path.is_file() and db_path.stat().st_size >= MIN_DB_BYTES


def build_database_from_sources(root: Path) -> None:
    """Run ``scripts.build_db`` with the project root on ``sys.path``."""
    root_str = str(root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    from scripts.build_db import build_database

    build_database()
