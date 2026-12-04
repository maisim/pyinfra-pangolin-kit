"""
The plugin manifest is a file nothing else reads.

`pyinfra-metadata.toml` is what tells pyinfra's plugin index that this package offers
operations, facts and server operations. Nothing imports it, so nothing noticed when it
went invalid — ``networking`` and ``tunneling`` are not in pyinfra's closed tag enum,
``parse_plugins`` raised, and none of the plugins were declared at all.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from pyinfra.api.metadata import parse_plugins

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST = REPO_ROOT / "pyinfra-metadata.toml"


def _plugins():
    return parse_plugins(MANIFEST.read_text(encoding="utf-8"))


def test_the_manifest_is_accepted() -> None:
    assert len(_plugins()) == 4


def test_every_plugin_module_exists() -> None:
    """
    A path that no longer resolves would otherwise surface when pyinfra loads the plugin.
    """
    for plugin in _plugins():
        assert (REPO_ROOT / plugin.path).is_file(), plugin.path
        assert plugin.type in {"operation", "fact", "deploy"}


def test_the_manifest_declares_the_deploy_entry() -> None:
    plugin = next(plugin for plugin in _plugins() if plugin.type == "deploy")

    assert plugin.path == "src/pyinfra_pangolin_kit/deploy.py"


def test_the_vendored_schema_accepts_deploy() -> None:
    schema = json.loads((REPO_ROOT / "pyinfra-metadata-schema-1.0.0.json").read_text(encoding="utf-8"))
    type_enum = schema["properties"]["pyinfra"]["properties"]["plugins"]["patternProperties"]["^.*$"]["properties"][
        "type"
    ]["enum"]

    assert "deploy" in type_enum


def test_pyproject_description_and_packaging_metadata() -> None:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]

    assert "Pangolin" in project["description"]
    assert project["license"] == {"text": "MIT"}
    assert project["keywords"]
    assert project["classifiers"]
    assert project["urls"]["Repository"].startswith("https://github.com/maisim/pyinfra-pangolin-kit")

    includes = data["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
    for name in ("LICENSE", "pyinfra-metadata.toml", "pyinfra-metadata-schema-1.0.0.json"):
        assert name in includes
