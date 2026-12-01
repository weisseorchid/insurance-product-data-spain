# Building the Package

This package uses JSONL source files and builds a SQLite database at package build time. This document explains the build process for maintainers and contributors.

## Quick Start

To build the package locally:

```bash
# 1. (Optional) Build the database from JSONL sources first.
#    The hatch build hook will do this automatically if the file is missing.
uv run python -m scripts.build_db

# 2. Build the sdist and wheel. Bare `uv build` is safe: the hook either
#    includes a complete insurance.db in the wheel or fails the build.
uv build

# 3. Verify the wheel contains the database and NOTICE
unzip -l dist/*.whl | grep -E 'insurance.db|NOTICE'
uv run python scripts/ci/check_package.py
```

`uv build --wheel` after `scripts.build_db` is still valid and slightly faster, because the hook can reuse the database already on disk. Do not use a wheel produced without this hook (or without a passing `check_package.py` run): an older `uv build` path produced a 23 KB wheel with no database.

## Why This Workflow?

**Problem**: Git doesn't handle binary files or large files well. Each commit of a 52MB database adds 52MB to repository history, even if only small changes were made.

**Solution**: Store source data as JSONL (one record per line), build the database from JSONL at package build time.

**Benefits**:
- **Diff-friendly**: Git diffs show only changed records, not entire files
- **Smaller repo**: JSONL compresses better and grows proportionally to actual changes
- **Deterministic builds**: Same JSONL input always produces the same database

## Build Process

### 1. Source Data (JSONL)

Data is stored as JSONL (JSON Lines) in `data/`:
- `insurance_companies.jsonl` - Insurance companies (1,068 records, ~2.8MB)
- `insurance_distributors.jsonl` - Distributors (~57,000 records, ~39MB)
- `insurance_branches.jsonl` - Insurance branches (20 records, ~2KB)

Each file:
- One JSON object per line
- Records sorted by primary key (company_key, distributor_key, code)
- Keys within each record alphabetically sorted
- Compact format (no pretty-printing)

Product records and analyses live under `data/products_by_insurance_company/` and are also required to build a complete database.

`data/runs.jsonl` is a local/CI run log. It is not included in the sdist or the wheel.

### 2. Database Build (`scripts/build_db.py`)

The build script:
1. Reads JSONL files
2. Validates with pydantic schemas
3. Creates SQLite tables
4. Sets `PRAGMA journal_mode=DELETE` (no WAL files, deterministic output)
5. Inserts data
6. Validates data consistency
7. Runs `VACUUM` to compact and ensure deterministic output

Output: `insurance_product_data_sp/data/insurance.db` (~52MB)

**Deterministic Build**: The combination of `journal_mode=DELETE` and `VACUUM` ensures that the same JSONL input always produces byte-identical database files, making builds reproducible.

### 3. Package Build (`uv build`) and the hatch hook

The wheel includes:
- Python code from `insurance_product_data_sp/`
- **Built database** at `insurance_product_data_sp/data/insurance.db`
- `NOTICE` (attribution and disclaimer)

The sdist includes:
- Python code and `py.typed`
- JSONL source files (`data/*.jsonl`, excluding `runs.jsonl`)
- The product tree (`data/products_by_insurance_company/`)
- Build scripts (`scripts/`, including the hatch hook)
- `NOTICE`, `LICENSE`, `README.md`, and `pyproject.toml`

It does **not** include the built database. Installing from the sdist rebuilds the database via the hook.

The hook lives in `scripts/hatch_build.py`. On a wheel build it:

1. Reuses `insurance.db` if the file exists and is at least 10 MB.
2. Otherwise runs `scripts.build_db` (this is what happens when the wheel is built from the sdist).
3. Fails the build if a complete database still cannot be produced.

This is why a hook exists: a guard that only checked for a pre-built database would make bare `uv build` *always* fail, because that command builds the wheel from the sdist, which has no `.db`. Rebuilding from the sources shipped in the sdist is the simplest way to make `uv build` either produce a correct wheel or fail loudly.

`[build-system] requires` lists `pydantic` and `sqlmodel` so the isolated build environment can run `scripts.build_db`. `loguru` is not required for the hook; `insurance_product_data_sp.core.logging` falls back to the standard library if it is missing.

Editable installs do not run the hook. From a checkout, run `uv run python -m scripts.build_db` before importing the stores or running tests.

### 4. CI Workflow

CI is split across two workflows, both of which run on every pull request and every push to `main`:

- `.github/workflows/checks.yml` — code validation: hygiene, secrets, lockfile, lint (3.12), and tests (3.10, 3.11, 3.12).
- `.github/workflows/package.yml` — packaging: `data-integrity`, `build-and-test-package`, and `test-package-install`.

GitHub Actions automatically:
1. Checks out code (includes JSONL files and the product tree)
2. Installs dependencies (`uv sync --frozen --all-extras`, which includes the `pipeline` extra)
3. Builds the database for the test jobs: `uv run python -m scripts.build_db`
4. Runs tests (against the built database)
5. Builds the sdist and wheel with `uv build` (the hook rebuilds the database inside the isolated build)
6. Verifies the wheel contains the database (`scripts/ci/check_package.py`)
7. Generates the npm data package (`uv run python -m scripts.build_npm`), checks the manifest and gzip size budget, typechecks a small TypeScript consumer, and runs `npm pack --dry-run`

## Dependencies

The core install (`pip install insurance-product-data-sp`) is `pydantic` and `sqlmodel` plus the bundled database. Pipeline tools used only by `scripts/` — `markitdown[pdf]`, `requests`, `beautifulsoup4`, `loguru`, `google-genai`, `mistralai`, and `python-dotenv` — are in the optional `pipeline` extra.

```bash
# Library users
pip install insurance-product-data-sp

# Maintainers running fetch / PDF / analysis scripts
pip install insurance-product-data-sp[pipeline]

# Contributors
uv sync --extra dev   # includes the pipeline extra plus pytest, ruff, ty, pre-commit
```

Narrower extras (`[sync]`, `[ai]`) remain available.

## Document Cache

The package **does not require** source PDFs or markdown files at build/install time. The database is built from:
- JSONL source data (companies, distributors, branches)
- Product analysis JSON files (in `data/products_by_insurance_company/*/analysis/`)

PDFs and markdown are stored in a local cache (`.cache/insurance-docs/`) for development but are not needed for package builds. The cache is gitignored and content-addressed by SHA256.

## CI Checks

The repository runs automated checks on every PR and push to main. Code validation jobs live in `.github/workflows/checks.yml`; packaging and data-integrity jobs live in `.github/workflows/package.yml`.

### Running Checks Locally

```bash
# All pre-commit checks (fast)
uv run pre-commit run --all-files

# Individual checks
uv run python scripts/ci/check_repo_hygiene.py
uv run python scripts/ci/check_data_integrity.py
uv lock --check
uv run python -m scripts.build_db
uv build
uv run python scripts/ci/check_package.py
uv run python -m scripts.build_npm
uv run python scripts/ci/check_npm_package.py
npx --yes -p typescript@5.7.3 tsc --noEmit -p tests/npm_consumer/tsconfig.json
uv run pytest -m 'not live' -v
```

### What Each Check Does

1. **Repository Hygiene** (`check_repo_hygiene.py`)
   - No tracked files matching `.env`, `*.db`, `*.pdf`, `.cache/`, etc.
   - No files over 1MB except allowlisted data files

2. **Secrets** (gitleaks in CI)
   - Scans for committed secrets/credentials

3. **Lockfile** (`uv lock --check`)
   - Ensures `uv.lock` is in sync with `pyproject.toml`

4. **Data Integrity** (`check_data_integrity.py`)
   - All JSONL files are valid JSON
   - Required fields present
   - No duplicate keys (except 16 known distributor duplicates)
   - Sorted by primary key

5. **Package** (`check_package.py`)
   - Wheel file is larger than 1 MB and contains `insurance.db` (>10 MB uncompressed)
   - Wheel contains `NOTICE`
   - Wheel metadata does not require `markitdown` or other pipeline extras
   - Install works in a clean venv without pipeline extras
   - Data counts: companies > 1000, distributors > 50000
   - sdist (when present) includes the product tree and `NOTICE`, and excludes `runs.jsonl`

6. **Code Quality** (pre-commit)
   - Ruff formatter and linter
   - Ty type checker
   - Standard file checks (YAML, TOML, merge conflicts, large files)

7. **Tests** (pytest)
   - Full test suite with coverage
   - Database built fresh from JSONL
   - Multi-version Python matrix (3.10, 3.11, 3.12)

8. **npm package** (`scripts.build_npm` and `scripts/ci/check_npm_package.py`)
   - Builds `npm/dist/` from the SQLite database (JSON payloads, manifest, types, helper)
   - Manifest hashes and sizes must match the files on disk
   - Distributors are omitted unless the package was built with `--include-distributors`
   - `npm pack` tarball must be at least 50 KB and at most 2 MB gzip
   - `tsc --noEmit` on `tests/npm_consumer/consumer.ts`

## For Package Users

**If you install from PyPI**: Just `pip install insurance-product-data-sp`. The wheel includes the pre-built database.

**If you install from source**:
```bash
git clone https://github.com/weisseorchid/insurance-product-data-spain
cd insurance-product-data-spain
uv sync --extra dev
uv run python -m scripts.build_db  # Build database first (editable installs skip the hook)
pip install -e .
```

**If you install from sdist**: The sdist includes JSONL sources and the product tree, not the built database. `pip install dist/*.tar.gz` runs the hatch hook, which rebuilds the database during the wheel build. You do not need to run `scripts.build_db` by hand for that path.

## Development Workflow

### Initial Setup

```bash
# Clone and install (dev extra includes pipeline tools)
git clone https://github.com/weisseorchid/insurance-product-data-spain
cd insurance-product-data-spain
uv sync --extra dev

# Build database (required for running code/tests against a checkout)
uv run python -m scripts.build_db
```

### Making Changes

**If you modify JSONL data or product analyses**:
```bash
# Rebuild database
uv run python -m scripts.build_db

# Run tests to verify
uv run pytest -m 'not live' -v
```

**If you modify Python code only**:
No need to rebuild the database unless tests fail.

### Before Committing

```bash
# Run pre-commit checks
uv run pre-commit run --all-files

# Run tests
uv run pytest -m 'not live' -v
```

## npm data package

The TypeScript client package is `@winzu/insurance-product-data-spain` and lives
in `npm/` (not `packages/npm`): this repository is not a monorepo, so a
top-level `npm/` directory is the simpler layout. Generated artefacts go to `npm/dist/`, which is gitignored; only the
package metadata, README, LICENSE, NOTICE and the helper source under `npm/src/`
are committed. `package.json` limits `"files"` to `dist`.

The payload is built from the same SQLite database as the Python wheel:

```bash
uv run python -m scripts.build_db
uv run python -m scripts.build_npm
uv run python scripts/ci/check_npm_package.py
# Optional: typecheck the committed consumer fixture (needs Node)
npx --yes -p typescript@5.7.3 tsc --noEmit -p tests/npm_consumer/tsconfig.json
# Optional: inspect what would be published (does not publish)
cd npm && npm pack --dry-run
```

`scripts.build_npm` reads Pydantic models through the library stores and writes
compact, key-sorted JSON, a `manifest.json` (version, `generated_at`, counts,
SHA-256 and byte size of every file), TypeScript types, and a tiny ESM helper.
Types are generated by a small Python emitter from `model_json_schema()` so the
generator stays a single Python command and the `.d.ts` output is deterministic.
CI still typechecks the result with `tsc`.

Distributors are omitted by default. To include them locally (not the CI
default):

```bash
uv run python -m scripts.build_npm --include-distributors=legal-only
uv run python -m scripts.build_npm --include-distributors=all
```

`legal-only` keeps known legal-person mediator classes and drops natural
persons and unclassified rows. Source markdown, PDFs, `runs.jsonl`,
`documents.jsonl` and `gaps.json` are never written.

The package is not published by this workflow. A later release job will
publish to npm only with an explicit OK, using the same version as the Python
package.

## Release Process

Publishing to PyPI is not done from a laptop and is not enabled by this document. When a release is later cut from a tag:

1. Update version in `insurance_product_data_sp/__version__.py`
2. `uv run python -m scripts.build_db` (optional; the hook rebuilds if needed)
3. `uv build`
4. `uv run python scripts/ci/check_package.py` (must pass)
5. Confirm `unzip -l dist/*.whl` lists `insurance.db` and `NOTICE`
6. Publish only through the agreed release workflow, and only with an explicit OK

Do not run `uv publish` with stored credentials.

## Troubleshooting

### Database file locked error

If you see "Cannot delete database file - file is locked":
- Close any database viewers (DB Browser, SQLiteStudio, etc.)
- Check for running Python processes
- Manually delete `insurance_product_data_sp/data/insurance.db` and retry

### Wheel doesn't contain database

The hatch hook should have failed the build rather than emit an empty wheel. If you still have a small wheel:

```bash
# Confirm the build used the hook (scripts/hatch_build.py) and failed or passed cleanly
ls -lh insurance_product_data_sp/data/insurance.db
rm -rf dist
uv build
unzip -l dist/*.whl | grep insurance.db
uv run python scripts/ci/check_package.py
```

If the hook cannot see the JSONL sources or the product tree (for example, an incomplete sdist), it fails with a message about the minimum database size.

### Tests fail after building database

The built database might be corrupt or incomplete. Try:
```bash
# Remove database and rebuild
rm insurance_product_data_sp/data/insurance.db
uv run python -m scripts.build_db

# Check database was created
ls -lh insurance_product_data_sp/data/insurance.db

# Run tests
uv run pytest -m 'not live' -v
```
