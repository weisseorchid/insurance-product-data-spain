# Building the Package

This package uses JSONL source files and builds a SQLite database at package build time. This document explains the build process for maintainers and contributors.

## Quick Start

To build the package locally:

```bash
# 1. (Optional) Build the database from JSONL sources first.
#    The hatch build hook will do this automatically if the file is missing.
uv run python -m scripts.lifecycle.build.build_db

# 2. Build the sdist and wheel. Bare `uv build` is safe: the hook either
#    includes a complete insurance.db in the wheel or fails the build.
uv build

# 3. Verify the wheel contains the database and NOTICE
unzip -l dist/*.whl | grep -E 'insurance.db|NOTICE'
uv run python scripts/ci/check_package.py
```

`uv build --wheel` after `scripts.lifecycle.build.build_db` is still valid and slightly faster, because the hook can reuse the database already on disk. Do not use a wheel produced without this hook (or without a passing `check_package.py` run): an older `uv build` path produced a 23 KB wheel with no database.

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

### 2. Database Build (`scripts/lifecycle/build/build_db.py`)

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

The hook lives in `scripts/lifecycle/build/hatch_build.py`. On a wheel build it:

1. Reuses `insurance.db` if the file exists and is at least 10 MB.
2. Otherwise runs `scripts.lifecycle.build.build_db` (this is what happens when the wheel is built from the sdist).
3. Fails the build if a complete database still cannot be produced.

This is why a hook exists: a guard that only checked for a pre-built database would make bare `uv build` *always* fail, because that command builds the wheel from the sdist, which has no `.db`. Rebuilding from the sources shipped in the sdist is the simplest way to make `uv build` either produce a correct wheel or fail loudly.

`[build-system] requires` lists `pydantic` and `sqlmodel` so the isolated build environment can run `scripts.lifecycle.build.build_db`. `loguru` is not required for the hook; `insurance_product_data_sp.core.logging` falls back to the standard library if it is missing.

Editable installs do not run the hook. From a checkout, run `uv run python -m scripts.lifecycle.build.build_db` before importing the stores or running tests.

### 4. CI Workflow

CI is split across two workflows, both of which run on every pull request and every push to `main`:

- `.github/workflows/checks.yml` â€” code validation: hygiene, secrets, lockfile, lint (3.12), and tests (3.10, 3.11, 3.12).
- `.github/workflows/package.yml` â€” packaging: `data-integrity`, `build-and-test-package`, `test-package-install`, and `npm-package`.

A third workflow, `.github/workflows/release.yml`, runs on a `v*` tag (and as a dry run via `workflow_dispatch`). It does not run on pull requests. See [Release Process](#release-process).

GitHub Actions automatically:
1. Checks out code (includes JSONL files and the product tree)
2. Installs dependencies (`uv sync --frozen --all-extras`, which includes the `pipeline` extra)
3. Builds the database for the test jobs: `uv run python -m scripts.lifecycle.build.build_db`
4. Runs tests (against the built database)
5. Builds the sdist and wheel with `uv build` (the hook rebuilds the database inside the isolated build)
6. Verifies the wheel contains the database (`scripts/ci/check_package.py`)
7. Generates the npm data package (`uv run python -m scripts.lifecycle.build.build_npm`), checks the manifest and gzip size budget, typechecks a small TypeScript consumer, and runs `npm pack --dry-run`

## Dependencies

The core install (`pip install insurance-product-data-sp`) is `pydantic` and `sqlmodel` plus the bundled database. Pipeline tools used only by `scripts/` â€” `markitdown[pdf]`, `requests`, `beautifulsoup4`, `loguru`, `google-genai`, `mistralai`, and `python-dotenv` â€” are in the optional `pipeline` extra.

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

The repository runs automated checks on every PR and push to main. Code validation jobs live in `.github/workflows/checks.yml`; packaging, data-integrity and npm-package jobs live in `.github/workflows/package.yml`. Releases are handled separately by `.github/workflows/release.yml`.

### Running Checks Locally

```bash
# All pre-commit checks (fast)
uv run pre-commit run --all-files

# Individual checks
uv run python scripts/ci/check_repo_hygiene.py
uv run python scripts/ci/check_data_integrity.py
uv lock --check
uv run python -m scripts.lifecycle.build.build_db
uv build
uv run python scripts/ci/check_package.py
uv run python -m scripts.lifecycle.build.build_npm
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

8. **npm package** (`scripts.lifecycle.build.build_npm` and `scripts/ci/check_npm_package.py`)
   - Builds `npm/dist/` from the SQLite database (JSON payloads, manifest, types, helper)
   - Manifest hashes and sizes must match the files on disk
   - Distributors are omitted unless the package was built with `--include-distributors`
   - Anonymous aggregates under `aggregates/` must be listed in the manifest and in `package.json` `exports`, hold only their model's fields, and respect the recorded suppression threshold
   - `npm pack` tarball must be at least 50 KB and at most 2 MB gzip
   - `tsc --noEmit` on `tests/npm_consumer/consumer.ts`

## For Package Users

**If you install from PyPI**: Just `pip install insurance-product-data-sp`. The wheel includes the pre-built database.

**If you install from source**:
```bash
git clone https://github.com/weisseorchid/insurance-product-data-spain
cd insurance-product-data-spain
uv sync --extra dev
uv run python -m scripts.lifecycle.build.build_db  # Build database first (editable installs skip the hook)
pip install -e .
```

**If you install from sdist**: The sdist includes JSONL sources and the product tree, not the built database. `pip install dist/*.tar.gz` runs the hatch hook, which rebuilds the database during the wheel build. You do not need to run `scripts.lifecycle.build.build_db` by hand for that path.

## Development Workflow

### Initial Setup

```bash
# Clone and install (dev extra includes pipeline tools)
git clone https://github.com/weisseorchid/insurance-product-data-spain
cd insurance-product-data-spain
uv sync --extra dev

# Build database (required for running code/tests against a checkout)
uv run python -m scripts.lifecycle.build.build_db
```

### Making Changes

**If you modify JSONL data or product analyses**:
```bash
# Rebuild database
uv run python -m scripts.lifecycle.build.build_db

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
uv run python -m scripts.lifecycle.build.build_db
uv run python -m scripts.lifecycle.build.build_npm
uv run python scripts/ci/check_npm_package.py
# Optional: typecheck the committed consumer fixture (needs Node)
npx --yes -p typescript@5.7.3 tsc --noEmit -p tests/npm_consumer/tsconfig.json
# Optional: inspect what would be published (does not publish)
cd npm && npm pack --dry-run
```

`scripts.lifecycle.build.build_npm` reads Pydantic models through the library stores and writes
compact, key-sorted JSON, a `manifest.json` (version, `generated_at`, counts,
SHA-256 and byte size of every file), TypeScript types, and a tiny ESM helper.
Types are generated by a small Python emitter from `model_json_schema()` so the
generator stays a single Python command and the `.d.ts` output is deterministic.
CI still typechecks the result with `tsc`.

Distributors are omitted by default. To include them locally (not the CI
default):

```bash
uv run python -m scripts.lifecycle.build.build_npm --include-distributors=legal-only
uv run python -m scripts.lifecycle.build.build_npm --include-distributors=all
```

`legal-only` keeps known legal-person mediator classes and drops natural
persons and unclassified rows. Source markdown, PDFs, `runs.jsonl`,
`documents.jsonl` and `gaps.json` are never written.

### Anonymous aggregates

Every build also writes ten small flat datasets to `npm/dist/aggregates/<name>.json`
(see `scripts/lifecycle/build/build_aggregates.py` and the table in [npm/README.md](../npm/README.md#aggregates)).
They count distributors and insurers by province, year, class, insurer and branch,
so a frontend can chart the market without the raw distributor rows. The raw rows
stay out of the package: distributors are still `counts.distributors: 0`.

Distributor-derived cells with fewer entries than the suppression threshold `k` keep
their row but get `count: null` and `suppressed: true`. The default is 5. Change it
with a flag or an environment variable (the flag wins); the value used is written to
`manifest.json` for each dataset:

```bash
uv run python -m scripts.lifecycle.build.build_npm --suppression-threshold=10
IPDS_SUPPRESSION_THRESHOLD=10 uv run python -m scripts.lifecycle.build.build_npm
```

Province names are mapped to two-digit INE codes by `scripts/constants/provinces.py`.
A spelling missing from that table lands in the `null` bucket and fails
`check_npm_package.py` (it is listed in the manifest as `unmapped_province_values`), so
add the alias there. A test also checks every province in `data/*.jsonl`.

The `package.yml` workflow generates and checks the npm package but does not
publish it. Publishing happens only from `.github/workflows/release.yml`, when
a release-please release is created (or a `v*` tag is pushed) and the GitHub
environment reviewers approve.

## Release Process

The SemVer policy, the commit conventions and the day-to-day flow are in
[CONTRIBUTING.md](../CONTRIBUTING.md#versioning). This section covers how the
workflow is built and the one-time setup.

The single version source is `insurance_product_data_sp/__version__.py`. Hatch
and the npm generator both read it. `npm/package.json` must be in lockstep in
the same commit. [release-please](https://github.com/googleapis/release-please)
(`release-please-config.json`, `.release-please-manifest.json`) bumps both
files and `CHANGELOG.md` in a release PR. The git tag is exactly `v` plus that
version, for example `v0.2.0`.

`.github/workflows/release.yml` runs on every push to `main`, on a push of a
`v*` tag, and as a dry run via `workflow_dispatch` (builds and verifies, never
publishes). Its jobs:

1. `release-please` (push to `main` only) opens or updates the release PR. When
   a release PR has just been merged, it creates the tag and the GitHub release.
2. `plan` decides whether this run builds and publishes: only when a release was
   just created, or a `v*` tag was pushed. A normal push to `main` stops here.
3. `verify-version` checks that the tag is `v` plus the version in
   `__version__.py`, and that `npm/package.json` has the same version
   (`scripts/ci/check_release_version.py`).
4. `build-python` builds the database (`scripts.lifecycle.build.build_db`), runs
   `pytest -m 'not live'`, builds the sdist and wheel, and runs
   `scripts/ci/check_package.py`.
5. `build-npm` builds the npm package (`scripts.lifecycle.build.build_db` then
   `scripts.lifecycle.build.build_npm`), runs `scripts/ci/check_npm_package.py`, typechecks the
   TypeScript consumer, and runs `npm pack --dry-run`.
6. `publish-pypi` publishes the wheel and sdist to PyPI from the `pypi`
   environment, using OIDC (`pypa/gh-action-pypi-publish`, no stored token). A
   version that already exists on PyPI is skipped.
7. `publish-npm` publishes `@winzu/insurance-product-data-spain` from `npm/` in
   the `npm` environment, using OIDC (`npm publish --access public
   --provenance`, Node >= 22.14 and npm >= 11.5.1, no stored token). A version
   that already exists on the npm registry is skipped, so `0.1.0` (already
   published by hand) will not be uploaded again.

Why the publish jobs live in `release.yml` and not in a separate reusable
workflow: a tag created by release-please with the default `GITHUB_TOKEN` does
not trigger a `push: tags` run (GitHub does not start workflows for events
caused by `GITHUB_TOKEN`), so the publish has to be chained from the same run.
Calling a separate reusable workflow for the publish step would change the
workflow identity that PyPI and npm see in the OIDC token, and
[PyPI does not support reusable workflows as trusted publishers](https://docs.pypi.org/trusted-publishers/troubleshooting/#reusable-workflows-on-github).
With everything in `release.yml`, both registries keep matching on the filename
`release.yml`.

Do not run `uv publish` or `npm publish` with a long-lived token, and do not
commit registry secrets.

### One-time setup

These steps are manual and only need doing once, before the first workflow
publish to each registry.

**Repository settings.** In *Settings* â†’ *Actions* â†’ *General* â†’ *Workflow
permissions*, tick *Allow GitHub Actions to create and approve pull requests*.
Without it the `release-please` job fails when it tries to open the release PR.
If the `pypi` or `npm` environment limits deployment branches or tags, allow
`main` as well as `v*` tags, because releases publish from the run on `main`.

**GitHub environments.** In the repository settings, create two environments
named `pypi` and `npm`. Giving each a required reviewer is recommended, so a
release still waits for approval before the publish jobs run. Optional
environment URLs:

- `pypi`: `https://pypi.org/project/insurance-product-data-sp/`
- `npm`: `https://www.npmjs.com/package/@winzu/insurance-product-data-spain`

**npm trusted publisher.** `@winzu/insurance-product-data-spain@0.1.0` is
already on the registry, so a trusted publisher can be configured now. Open
[the package page](https://www.npmjs.com/package/@winzu/insurance-product-data-spain),
go to *Package settings* â†’ *Trusted Publisher*, choose GitHub Actions, and
enter:

- Organization or user: `weisseorchid`
- Repository: `insurance-product-data-spain`
- Workflow filename: `release.yml` (the filename only, not a path)
- Environment name: `npm`

Allow this publisher to run `npm publish` (direct publish), not only a
staged publish.

**PyPI pending publisher.** The Python package has not been published yet,
so this is a *pending* publisher (it does not reserve the project name until
the first successful upload). The current distribution name is
`insurance-product-data-sp`; that name is still undecided, so do not
register a different name, and do not merge the first release PR (or push a
`v*` tag), which would publish to PyPI, until the name is settled. When you are ready, on
[your PyPI publishing page](https://pypi.org/manage/account/publishing/)
add a pending GitHub publisher with:

- PyPI project name: `insurance-product-data-sp`
- Owner: `weisseorchid`
- Repository: `insurance-product-data-spain`
- Workflow: `release.yml`
- Environment: `pypi`

A pending publisher may expire if it is unused; register it shortly before
the first PyPI release. If someone else takes the name first, the pending
publisher is invalidated and you will need to register again under whatever
name you then use.

### Cutting a release

See [CONTRIBUTING.md](../CONTRIBUTING.md#how-a-release-happens): merge the
release PR that release-please keeps open, and approve the `pypi` and `npm`
environment deployments if required reviewers are configured. Do this only with
an explicit OK to publish, and only after the PyPI name is settled, because the
first release will upload to PyPI.

`workflow_dispatch` on `release.yml` is a dry run: it verifies and builds,
but it does not publish even if *dry-run* is turned off. Only a created release
or a `v*` tag push publishes.

### Local npm publish (emergency only)

Prefer the release workflow. If you ever have to publish from a laptop
anyway, from the repository root, with `main` checked out and clean:

```bash
git pull
uv sync
uv run python -m scripts.lifecycle.build.build_db
uv run python -m scripts.lifecycle.build.build_npm
uv run python scripts/ci/check_npm_package.py
cd npm
npm pack --dry-run
npm login
npm publish --access public
```

`scripts.lifecycle.build.build_db` is required: the npm generator reads `insurance.db`, which
is not in git. On WSL, `npm login` may fail to open a browser (`Set the
BROWSER environment variable to your desired browser`). Do not press Enter
on the prompt; copy the printed `https://www.npmjs.com/login?next=/login/cli/...`
URL into the Windows browser and finish the login there. Alternatively, set
`BROWSER` to a Windows browser, for example:

```bash
export BROWSER="/mnt/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
```

A published version cannot be reused. If you unpublish, that version number
stays reserved.

## Troubleshooting

### Database file locked error

If you see "Cannot delete database file - file is locked":
- Close any database viewers (DB Browser, SQLiteStudio, etc.)
- Check for running Python processes
- Manually delete `insurance_product_data_sp/data/insurance.db` and retry

### Wheel doesn't contain database

The hatch hook should have failed the build rather than emit an empty wheel. If you still have a small wheel:

```bash
# Confirm the build used the hook (scripts/lifecycle/build/hatch_build.py) and failed or passed cleanly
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
uv run python -m scripts.lifecycle.build.build_db

# Check database was created
ls -lh insurance_product_data_sp/data/insurance.db

# Run tests
uv run pytest -m 'not live' -v
```
