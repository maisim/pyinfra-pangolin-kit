# Contributing

Thanks for helping. GitHub is the canonical repository: open issues and pull requests there.

## Development setup

Requirements: Python 3.11–3.14 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/maisim/pyinfra-pangolin-kit.git
cd pyinfra-pangolin-kit
uv sync --group dev
```

## Checks

```bash
uv run pytest -q
uv run prek run --all-files
uv build
uvx twine check dist/*
```

The CI runs the same checks on Python 3.11 through 3.14 against public PyPI.

## Pull requests

- Keep one focused change per pull request.
- Target `main`; `<major>.x` branches are maintenance lines, not development branches.
- Add or update tests for behavior changes.
- Update `README.md` and `CHANGELOG.md` for user-facing changes.
- Use the project's conventional commit style (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
- Keep code, documentation, and commit messages in English.
- Never commit secrets: `detect-secrets` runs in the pre-commit suite. <!-- pragma: allowlist secret -->

GitHub Actions must be green before a pull request is merged.
