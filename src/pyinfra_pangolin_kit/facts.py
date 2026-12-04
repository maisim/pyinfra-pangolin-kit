from __future__ import annotations

import re
import shlex
from typing import Iterable

from pyinfra.api import FactBase

from pyinfra_pangolin_kit.models import DEFAULT_NEWT_BINARY_PATH, DEFAULT_PANGOLIN_PROJECT_DIR


class NewtVersion(FactBase):
    """
    Returns the installed Newt version, or None when the binary is absent.

    A three-segment version is extracted from the output; when the regex does not match,
    the raw output is returned so an unexpected format is still visible.
    """

    default = staticmethod(lambda: None)

    def command(self, binary_path: str = DEFAULT_NEWT_BINARY_PATH) -> str:
        quoted_path = shlex.quote(binary_path)
        return (
            f"if [ -x {quoted_path} ]; then "
            f"{quoted_path} --version 2>/dev/null || {quoted_path} version 2>/dev/null; "
            "fi"
        )

    def process(self, output: Iterable[str]):
        rendered = "".join(output).strip()
        if not rendered:
            return None

        match = re.search(r"(\d+\.\d+\.\d+)", rendered)
        return match.group(1) if match else rendered


class PangolinComposeVersions(FactBase):
    """
    Returns a dict mapping compose service names to their current image tag from ``docker-
    compose.yml``. Services pinned to ``latest`` are included as-is; services without an
    image tag (or with only a digest) are omitted.

    The scanner expects the conventional layout: a top-level ``services:`` block,
    service keys indented by two spaces and ``image:`` indented by four.

    .. code:: python

        {"pangolin": "1.8.0", "gerbil": "1.1.0", "traefik": "v3.2.0", "crowdsec": "1.6.8"}
    """

    default = dict

    def command(self, project_dir: str = DEFAULT_PANGOLIN_PROJECT_DIR) -> str:
        compose_file = shlex.quote(f"{project_dir}/docker-compose.yml")
        # Extract service→tag pairs using a small scanner on the remote host.
        # We avoid PyYAML (may not be present) and key by the compose service name,
        # which is the contract `update_pangolin_stack` uses.
        script = r"""
import json, re, sys

result = {}
in_services = False
service = None
service_re = re.compile(r"^  [\"']?([A-Za-z0-9_.-]+)[\"']?:\s*(?:#.*)?$")
image_re = re.compile(r"^    image:\s*(.*?)\s*(?:#.*)?$")

for line in open(sys.argv[1]):
    stripped = line.rstrip("\n")
    if not in_services:
        if re.match(r"^services:\s*(?:#.*)?$", stripped):
            in_services = True
        continue
    if stripped and not stripped.startswith((" ", "\t")):
        in_services = False
        service = None
        continue
    match = service_re.match(stripped)
    if match:
        service = match.group(1)
        continue
    if service is None:
        continue
    image_match = image_re.match(stripped)
    if not image_match:
        continue
    image = image_match.group(1).strip().strip("\"'")
    if not image or "@" in image:
        continue
    last = image.rsplit("/", 1)[-1]
    if ":" not in last:
        continue
    tag = last.rsplit(":", 1)[1].strip()
    if tag:
        result[service] = tag

print(json.dumps(result))
"""
        # pyinfra gathers a fact before it runs any operation, so on a host the deploy is about to
        # install onto, the file is not there yet. Reading it would fail, pyinfra would drop the
        # host, and the first install could never happen — while both callers are written for
        # exactly that state: `pangolin_stack` installs when the answer is empty, and
        # `update_pangolin_stack` does nothing.
        return f"if [ -f {compose_file} ]; then python3 -c {shlex.quote(script)} {compose_file}; else echo '{{}}'; fi"

    def process(self, output: Iterable[str]) -> dict:
        import json

        rendered = "".join(output).strip()
        if not rendered:
            return {}
        try:
            return json.loads(rendered)
        except json.JSONDecodeError:
            return {}


class PangolinBadgerVersion(FactBase):
    """
    Returns the Badger plugin version configured in ``config/traefik/traefik_config.yml``,
    or None if absent. The first ``version:`` match wins; Badger is listed before the
    optional CrowdSec plugin.

    .. code:: python

        "v1.2.0"
    """

    default = staticmethod(lambda: None)

    def command(self, project_dir: str = DEFAULT_PANGOLIN_PROJECT_DIR) -> str:
        traefik_config = shlex.quote(f"{project_dir}/config/traefik/traefik_config.yml")
        script = (
            "import re, sys; "
            "text = open(sys.argv[1]).read() if __import__('os').path.exists(sys.argv[1]) else ''; "
            "m = re.search(r'version:\\s*\"?\\s*(v?[\\d.]+)\"?', text); "
            "print(m.group(1) if m else '')"
        )
        return f"python3 -c {shlex.quote(script)} {traefik_config}"

    def process(self, output: Iterable[str]):
        rendered = "".join(output).strip()
        return rendered if rendered else None
