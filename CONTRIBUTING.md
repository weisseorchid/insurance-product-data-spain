## Contributing

We welcome contributions! If you have an idea for improvement or find a bug, please feel free to open an issue or submit a pull request.

## Pull requests

Work on a branch and open a pull request against `main`. Do not push commits
or tags to the default branch.

## Developing

### Script Configuration

All script configuration (paths, API settings) lives in `scripts/config.py`. Do not create additional config modules.

### Usage of uv

We use [uv](https://docs.astral.sh/uv/) as package and project manager.

#### Installation

To install `uv`, check the documentation on [Installing uv](https://docs.astral.sh/uv/getting-started/installation/).

#### Create an environment and sync it

You can use `uv sync --extra dev` to create a project virtual environment (if it does not already exist) and sync
the project's development and pipeline dependencies with the environment.

```bash
uv sync --extra dev
```

The core package depends only on `pydantic` and `sqlmodel`. Pipeline tools used by `scripts/` (`markitdown`, HTTP clients, LLM SDKs, and so on) are in the `pipeline` extra, which the `dev` extra includes. After syncing, build the database before running tests:

```bash
uv run python -m scripts.build_db
```

#### Use a specific Python version (optional)

If you need to work with a specific version of Python, you can create a new virtual environment for that version
and run the sync command:

```bash
uv venv --python 3.12
uv sync --extra dev
```

More detailed options are described on the [Using Python environments](https://docs.astral.sh/uv/pip/environments/) documentation.

#### Add a new dependency

Simply use the `uv add` command. The `pyproject.toml` and `uv.lock` files will be updated.

```bash
uv add [OPTIONS] <PACKAGES|--requirements <REQUIREMENTS>>
```

## Coding Style Guidelines

We use the following tools to enforce code style:

- [Ruff](https://docs.astral.sh/ruff/), as linter and code formatter
- [ty](https://github.com/pre-commit/mirrors-ty), as static type checker

A set of styling checks, as well as regression tests, are defined and managed through the [pre-commit](https://pre-commit.com/) framework.
To ensure that those scripts run automatically before a commit is finalized, install `pre-commit` on your local repository:

```bash
pre-commit install
```

To run the checks on-demand, run:

```bash
pre-commit run --all-files
```

Note: Checks like `Ruff` will "fail" if they modify files. This is because `pre-commit` doesn't like to see files modified by its hooks. In these cases, `git add` the modified files and `git commit` again.

## Tests

When submitting a new feature or fix, please consider adding a short test for it.

```bash
# Run tests
uv run pytest
```

## Versioning

This repository publishes two packages under the same version number:

- Python: `insurance-product-data-sp` (the PyPI name is still pending; see
  [docs/BUILDING.md](docs/BUILDING.md#release-process))
- npm: `@winzu/insurance-product-data-spain`

### SemVer

We follow [Semantic Versioning](https://semver.org/). This is a data package,
so the public contract includes the Python API, the Pydantic models, and the
npm JSON files and TypeScript types.

- **MAJOR** — a breaking change to that contract, for example a removed or
  renamed field, a changed type or primary key, a removed npm export, or
  generated `.d.ts` that is not backward compatible.
- **MINOR** — a backward-compatible addition, for example a new public API,
  an additive model field, or a new npm dataset.
- **PATCH** — a bug fix, or a data refresh that does not change the schema
  (updated registry rows, new or corrected product analyses of the same
  shape).

The package is still `0.y.z`. Before `1.0.0`, a breaking change may ship as a
MINOR bump (for example `0.2.0`) rather than `1.0.0`. Do not put breaking
changes in a PATCH bump. Reserve `1.0.0` for when the public schema and APIs
are treated as stable.

`schema_version` on product analyses is a separate field. It is not the
package version.

### Where the version lives

The single source of truth is `insurance_product_data_sp/__version__.py`
(currently `__version__ = "0.1.0"`). Hatch reads it via
`[tool.hatch.version]` in `pyproject.toml`. `npm/package.json` must declare
the same `version` in the same commit.

`scripts.build_npm` can rewrite `package.json` so it matches
`__version__.py`, but a release must not rely on that: commit the matching
file. There is no version-bump script; edit both files by hand.

To check that they match, from the repository root:

```bash
uv run python scripts/ci/check_release_version.py
```

The script prints `version=<pep440>` and exits 0 when they agree. Pass
`--tag v0.2.0` (use the real tag) to also check that the tag is exactly `v`
plus that version. The same script runs in `.github/workflows/release.yml`.
It is not part of the pull-request checks in `checks.yml` or `package.yml`.

When you bump the version, also update
`tests/test_check_release_version.py`: `test_repo_versions_are_in_lockstep`
currently asserts `0.1.0`.

There is no changelog in the repository today. A `CHANGELOG.md` is welcome
but not required.

### Cutting a release

Do not tag, publish, or push to `main` without an explicit OK. Do not push
`v0.1.0` unless the first PyPI upload is intentional: npm will skip that
version (it is already published) and PyPI will create the project under the
current name `insurance-product-data-sp`, which is still undecided.

1. Open a pull request that bumps `insurance_product_data_sp/__version__.py`,
   `npm/package.json`, and the lockstep test. Merge it only after review.
2. On `main`, confirm CI is green on the merge commit.
3. Tag that commit and push the tag (example for `0.2.0`):

   ```bash
   git tag v0.2.0
   git push origin v0.2.0
   ```

   The tag must be exactly `v` plus the version. CI does not create tags.
4. If the `pypi` and `npm` GitHub environments have required reviewers,
   approve the deployments.

`.github/workflows/release.yml` then verifies the tag and versions, builds
the database, runs `pytest -m 'not live'`, builds and checks the Python and
npm packages, and publishes to PyPI (`skip-existing: true`) and to npm
(`npm publish --access public --provenance`, skipping a version that already
exists).

`workflow_dispatch` on that workflow is a dry run: it verifies and builds,
but it never publishes, even if the *dry-run* input is turned off. Only a
`v*` tag push publishes.

One-time trusted-publisher setup (GitHub environments, npm and PyPI OIDC) is
documented in [docs/BUILDING.md](docs/BUILDING.md#release-process).

### After a publish

- PyPI: <https://pypi.org/project/insurance-product-data-sp/> (once the name
  is settled and the first upload has succeeded)
- npm: <https://www.npmjs.com/package/@winzu/insurance-product-data-spain>
- jsDelivr, for example:
  `https://cdn.jsdelivr.net/npm/@winzu/insurance-product-data-spain@0.2.0/dist/products/by-company/C0058.json`

If a version already exists on a registry, the publish job for that registry
skips the upload. Never move or reuse a tag for a version that has already
been published. A published version cannot be overwritten; if you unpublish,
that number stays reserved. Ship a fix as a new version, with a new tag.
