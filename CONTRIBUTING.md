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
uv run python -m scripts.lifecycle.build.build_db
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

Versions are chosen and released by [release-please](https://github.com/googleapis/release-please).
You do not edit the version by hand and you do not push tags.

### SemVer

We follow [Semantic Versioning](https://semver.org/). This is a data package,
so the public contract includes the Python API, the Pydantic models, and the
npm JSON files and TypeScript types.

- **MAJOR** â€” a breaking change to that contract, for example a removed or
  renamed field, a changed type or primary key, a removed npm export, or
  generated `.d.ts` that is not backward compatible.
- **MINOR** â€” a backward-compatible addition, for example a new public API,
  an additive model field, or a new npm dataset.
- **PATCH** â€” a bug fix, or a data refresh that does not change the schema
  (updated registry rows, new or corrected product analyses of the same
  shape).

`schema_version` on product analyses is a separate field. It is not the
package version.

### Commit messages decide the version

Write [Conventional Commits](https://www.conventionalcommits.org/). With
squash merges the **pull request title** becomes the commit message, so the
`pr-title` check enforces the format on the title.

| Title / commit | Bump | Changelog section |
| --- | --- | --- |
| `fix: ...` | patch | Bug Fixes |
| `feat: ...` | minor | Features |
| `feat!: ...` or a `BREAKING CHANGE:` footer | major (minor while `0.y.z`, see below) | the type's section, flagged as breaking |
| `data: ...`, `perf:`, `revert:`, `deps:` | patch | Data, Performance Improvements, Reverts, Dependencies |
| `docs:`, `build:`, `ci:`, `chore:`, `refactor:`, `style:`, `test:` | none on their own | hidden |

A release PR is only opened or updated when there is at least one commit in a
visible section (the rows above the last one). Hidden types never open a
release by themselves; they ride along in the next release.

Pick the type for what the change does to users of the package. A schema or
contract-breaking change needs `!` (or the footer) even if the type is `fix`.
A data refresh that changes nothing in the schema is `data:`.

**Before 1.0.0.** The package is `0.y.z`, so the release-please config has
`bump-minor-pre-major: true` and `bump-patch-for-minor-pre-major: false`:

- a breaking change (`feat!:`) bumps the MINOR, for example `0.2.0` to `0.3.0`;
- a `feat:` also bumps the MINOR, for example `0.1.0` to `0.2.0`;
- a `fix:` or `data:` bumps the PATCH.

`1.0.0` is never chosen automatically. When the public schema and APIs are
stable, add a commit with the footer `Release-As: 1.0.0` (or set
`release-as` in `release-please-config.json`).

### Where the version lives

The source of truth is `insurance_product_data_sp/__version__.py`. Hatch reads
it via `[tool.hatch.version]` in `pyproject.toml`, so `pyproject.toml` and
`uv.lock` never carry the version. `npm/package.json` must declare the same
`version`. release-please updates both files, plus `CHANGELOG.md` and
`.release-please-manifest.json`, in the release PR. The `__version__` line sits
between `x-release-please-start-version` and `x-release-please-end` comments;
keep them.

To check that the files match, from the repository root:

```bash
uv run python scripts/ci/check_release_version.py
```

The script prints `version=<pep440>` and exits 0 when they agree. Pass
`--tag v0.2.0` (use the real tag) to also check the tag is `v` plus that
version. The release workflow runs it before building anything.

### How a release happens

1. Merge feature PRs into `main` as usual. Nothing is published by these merges.
2. On every push to `main`, the `release` workflow runs release-please, which
   opens or updates one PR titled `chore: release X.Y.Z`. It contains the
   version bumps and the `CHANGELOG.md` entry. Review it like any other PR.
3. Merging that release PR is what releases. release-please creates the tag
   `vX.Y.Z` and the GitHub release, and the same workflow run then verifies the
   versions, builds, and publishes to PyPI and npm. If the `pypi` and `npm`
   GitHub environments have required reviewers, approve the deployments.

Do not merge the release PR unless you mean to publish. To change the proposed
version, merge a commit with a `Release-As: X.Y.Z` footer, or edit the PR.

The release PR is opened with the default `GITHUB_TOKEN`, and GitHub does not
start other workflows for PRs or tags created that way. So the `checks` and
`package` workflows do not run on the release PR by themselves. Close and
reopen it, or push an empty commit to its branch, to run them. The publish run
repeats the offline tests and builds anyway.

`workflow_dispatch` on `release.yml` is a dry run: it verifies and builds but
never publishes. A manually pushed `v*` tag still publishes through the same
jobs, for the rare case where release-please cannot be used. Never move or
reuse a tag for a version that has already been published.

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
