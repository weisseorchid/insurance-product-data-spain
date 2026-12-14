"""Configuration settings for the sync scripts."""

from pathlib import Path

# Base paths
PROJECT_ROOT = Path(__file__).parent.parent
BASE_STORAGE_PATH: Path = PROJECT_ROOT / "data"

# Product data storage
PRODUCTS_STORAGE_PATH: Path = BASE_STORAGE_PATH / "products_by_insurance_company"

# Legacy JSON paths. Readers may fall back to these when the JSONL file is missing
# (e.g. an old local checkout). sync_data no longer writes them.
INSURANCE_COMPANIES_JSON: Path = BASE_STORAGE_PATH / "insurance_companies.json"
INSURANCE_DISTRIBUTORS_JSON: Path = BASE_STORAGE_PATH / "insurance_distributors.json"

# JSONL source data paths (canonical format)
INSURANCE_COMPANIES_JSONL: Path = BASE_STORAGE_PATH / "insurance_companies.jsonl"
INSURANCE_DISTRIBUTORS_JSONL: Path = BASE_STORAGE_PATH / "insurance_distributors.jsonl"
INSURANCE_BRANCHES_JSONL: Path = BASE_STORAGE_PATH / "insurance_branches.jsonl"

# Package data path (SQLite database built by scripts.lifecycle.build.build_db)
PACKAGE_DATA_PATH: Path = PROJECT_ROOT / "insurance_product_data_sp" / "data"

# API settings
DEFAULT_TIMEOUT: int = 30
MAX_RETRIES: int = 3
