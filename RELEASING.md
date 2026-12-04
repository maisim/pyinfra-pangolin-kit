# Releasing

Releases are tag-driven and published from GitHub Actions. No PyPI token is stored: the publish
job uses Trusted Publishing (OIDC) with the `pypi` environment.

## Branch and version policy

`main` is the development branch and supports the latest pyinfra major (3.x today). When pyinfra
publishes a new major:

1. Create `<old-major>.x` (for example `3.x`) at the last release that supports the previous major.
2. Move `main` to the new pyinfra major and widen the dependency range there.
3. Backport fixes to the maintenance branch and release from it.

Package versions stay independent of pyinfra's: they track this package's API and maturity, not the
dependency's major. The supported pyinfra range is declared in `pyproject.toml`
(`pyinfra>=3.11,<4`). Pull requests target `main`; `<major>.x` branches are maintenance lines, not
development branches.

## Checklist

1. Bump `version` in `pyproject.toml`, update `CHANGELOG.md`, and merge the pull request.
2. Confirm that `main` is green.
3. Tag the release and push it:

   ```bash
   git tag -a v0.1.0 -m "v0.1.0"
   git push origin v0.1.0
   ```

4. The tag workflow runs the tests, builds, publishes to PyPI, and creates the GitHub Release.
5. Verify the PyPI page and a clean install:

   ```bash
   uv venv /tmp/ppk-verify
   uv pip install --python /tmp/ppk-verify/bin/python pyinfra-pangolin-kit==0.1.0
   /tmp/ppk-verify/bin/python -c "import pyinfra_pangolin_kit; print('ok')"
   ```

## Rules

- Never re-tag a published version: PyPI cannot overwrite it. If an artifact is wrong, yank the
  version and release the next patch.
- A re-run of the same tag is safe: the PyPI publish uses `skip-existing`, and the GitHub Release
  upload uses `--clobber`.
