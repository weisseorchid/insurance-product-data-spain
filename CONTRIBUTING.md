## Contributing

We welcome contributions! If you have an idea for improvement or find a bug, please feel free to open an issue or submit a pull request.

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
