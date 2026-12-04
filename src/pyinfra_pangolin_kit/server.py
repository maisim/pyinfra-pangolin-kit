"""
Operations for managing a Pangolin server stack (Docker Compose).

Public entry points
-------------------
``pangolin_stack``
    Install on first run from the official manual layout, then delegate to the
    update operation on subsequent runs.

``update_pangolin_stack``
    Re-render ``docker-compose.yml`` with the requested image tags, update the
    Badger plugin version, and run ``down → pull → up -d`` per round.

Prerequisites: Docker Engine with the Compose plugin on the target host, plus
``python3``, ``curl``, ``tar``, ``sed``, ``grep``, ``date`` and ``mktemp``. The
four files written on a fresh install come from the official manual:
https://docs.pangolin.net/self-host/manual/docker-compose
"""

from __future__ import annotations

import io
import shlex
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pyinfra import host
from pyinfra.api import HiddenValue, OperationError, operation
from pyinfra.operations import files

from pyinfra_pangolin_kit.facts import PangolinBadgerVersion, PangolinComposeVersions
from pyinfra_pangolin_kit.models import (
    DEFAULT_BADGER_VERSION,
    DEFAULT_CROWDSEC_PLUGIN_VERSION,
    DEFAULT_CROWDSEC_VERSION,
    DEFAULT_GERBIL_VERSION,
    DEFAULT_PANGOLIN_PROJECT_DIR,
    DEFAULT_PANGOLIN_VERSION,
    DEFAULT_TRAEFIK_VERSION,
    unmask,
)
from pyinfra_pangolin_kit.versions import compute_upgrade_path, resolve_available_versions

_TEMPLATE_DIR = Path(__file__).parent / "templates"
_JINJA = Environment(
    loader=FileSystemLoader(str(_TEMPLATE_DIR)),
    undefined=StrictUndefined,
    keep_trailing_newline=True,
)

_CROWDSEC_KEY_PLACEHOLDER = "PUT_YOUR_BOUNCER_KEY_HERE_OR_IT_WILL_NOT_WORK"


# ---------------------------------------------------------------------------
# Pure rendering helpers
# ---------------------------------------------------------------------------


def render_compose(
    *,
    pangolin_version: str,
    gerbil_version: str,
    traefik_version: str,
    crowdsec: bool = False,
    crowdsec_version: str | None = None,
) -> str:
    """
    Render ``docker-compose.yml`` from the official manual layout.

    + pangolin_version: Pangolin image tag (e.g. ``"1.26.0"``)
    + gerbil_version: Gerbil image tag
    + traefik_version: Traefik image tag
    + crowdsec: include the CrowdSec service
    + crowdsec_version: CrowdSec image tag, required when *crowdsec* is true

    Raises:
        ValueError: when *crowdsec* is true and *crowdsec_version* is missing, rather
            than rendering an ``image: ...:None`` service.
    """
    if crowdsec and not crowdsec_version:
        raise ValueError("crowdsec_version is required when crowdsec is True")

    return _JINJA.get_template("docker-compose.yml.j2").render(
        pangolin_version=pangolin_version,
        gerbil_version=gerbil_version,
        traefik_version=traefik_version,
        crowdsec=crowdsec,
        crowdsec_version=crowdsec_version,
    )


def render_config_files(
    *,
    base_domain: str,
    dashboard_domain: str,
    letsencrypt_email: str,
    server_secret: str,
    badger_version: str,
    crowdsec: bool = False,
    crowdsec_lapi_key: str | None = None,
) -> dict[str, str]:
    """
    Render the configuration tree, keyed by path relative to the project directory.

    + base_domain: domain under which Pangolin publishes resources
    + dashboard_domain: dashboard hostname
    + letsencrypt_email: ACME account email
    + server_secret: ``server.secret`` from ``config.yml``
    + badger_version: Traefik Badger plugin version
    + crowdsec: render the CrowdSec files and Traefik blocks
    + crowdsec_lapi_key: bouncer key; when absent the placeholder is rendered and
      :func:`pangolin_stack` generates the real key after the first start
    """
    rendered = {
        "config/config.yml": _JINJA.get_template("config/config.yml.j2").render(
            base_domain=base_domain,
            dashboard_domain=dashboard_domain,
            server_secret=server_secret,
        ),
        "config/traefik/traefik_config.yml": _JINJA.get_template("config/traefik/traefik_config.yml.j2").render(
            badger_version=badger_version,
            letsencrypt_email=letsencrypt_email,
            crowdsec=crowdsec,
            crowdsec_plugin_version=DEFAULT_CROWDSEC_PLUGIN_VERSION,
        ),
        "config/traefik/dynamic_config.yml": _JINJA.get_template("config/traefik/dynamic_config.yml.j2").render(
            dashboard_domain=dashboard_domain,
            crowdsec=crowdsec,
            crowdsec_lapi_key=crowdsec_lapi_key or _CROWDSEC_KEY_PLACEHOLDER,
        ),
    }
    if crowdsec:
        rendered.update(
            {
                "config/crowdsec/profiles.yaml": _JINJA.get_template("config/crowdsec/profiles.yaml").render(),
                "config/crowdsec/acquis.d/traefik.yaml": _JINJA.get_template(
                    "config/crowdsec/acquis.d/traefik.yaml"
                ).render(),
                "config/crowdsec/acquis.d/appsec.yaml": _JINJA.get_template(
                    "config/crowdsec/acquis.d/appsec.yaml"
                ).render(),
            }
        )
    return rendered


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _resolve_setting(value, data_key: str, default=None):
    """
    Resolve a setting with the conventional priority: explicit argument, then
    ``host.data[data_key]``, then *default*.
    """
    if value is not None:
        return value
    data_value = host.data.get(data_key)
    return data_value if data_value is not None else default


def _resolve_bool(value, data_key: str, default: bool = False) -> bool:
    """
    Resolve a boolean with the argument → host.data → default priority.
    """
    if value is not None:
        return bool(value)
    data_value = host.data.get(data_key)
    return bool(data_value) if data_value is not None else default


def _resolve_version(value, data_key: str, default: str) -> str:
    """
    Resolve an image tag with the argument → host.data → default priority.
    """
    return str(_resolve_setting(value, data_key, default))


def _docker_preflight_cmd() -> str:
    """
    Fail early, at execution time, when Docker or the compose plugin is absent.

    This is a command rather than a fact because pyinfra gathers facts before it runs
    ``pyinfra_docker.deploy_docker()`` in the same deploy.
    """
    return (
        "command -v docker >/dev/null 2>&1 && "
        "{ docker compose version >/dev/null 2>&1 || docker-compose version >/dev/null 2>&1; } || "
        "{ echo 'Docker Engine with the compose plugin is required; "
        "run pyinfra_docker.deploy_docker() first.' >&2; exit 1; }"
    )


def _docker_compose_cmd(project_dir: str) -> str:
    """
    Return a shell fragment that invokes docker compose (v2) with a fallback to docker-
    compose (v1), pointing at *project_dir*/docker-compose.yml.
    """
    qd = shlex.quote(project_dir)
    return (
        f"$(docker compose version >/dev/null 2>&1 "
        f"&& printf 'docker compose' || printf 'docker-compose') "
        f"-f {qd}/docker-compose.yml"
    )


def _health_check_cmd(project_dir: str, timeout_seconds: int = 300) -> str:
    """
    Poll ``docker compose ps -a`` until no container is stopped, restarting, starting or
    unhealthy.
    """
    compose = _docker_compose_cmd(project_dir)
    return (
        f"end=$(( $(date +%s) + {timeout_seconds} )); "
        f"while [ $(date +%s) -lt $end ]; do "
        f"  {compose} ps -a 2>/dev/null | grep -qiE 'Exited|Restarting|starting|unhealthy' || break; "
        f"  sleep 5; "
        f"done; "
        f"[ $(date +%s) -lt $end ] || "
        f"  {{ echo 'Health check timed out after {timeout_seconds}s'; exit 1; }}"
    )


def _backup_cmd(project_dir: str, backup_dir: str | None) -> str:
    """
    Archive ``docker-compose.yml`` and ``config/`` before an upgrade round.

    Only called when at least one upgrade round exists; a fresh install and a no-op update
    write no backup. Without *backup_dir*, the tarball lands in *project_dir*.
    """
    qd = shlex.quote(project_dir)
    if backup_dir:
        qb = shlex.quote(backup_dir)
        dest = f"{qb}/pangolin-$(date +%Y%m%d-%H%M%S).tar.gz"
        return f"mkdir -p {qb} && tar -czf {dest} -C {qd} docker-compose.yml config; rc=$?; [ $rc -le 1 ]"
    dest = f"{qd}/pangolin-backup-$(date +%Y%m%d-%H%M%S).tar.gz"
    return f"tar -czf {dest} -C {qd} docker-compose.yml config; rc=$?; [ $rc -le 1 ]"


def _sed_badger_version(traefik_config_file: str, new_version: str) -> str:
    """
    Update the Badger plugin version in ``traefik_config.yml``, quoted or not.
    """
    qf = shlex.quote(traefik_config_file)
    expression = (
        f's|(version:[[:space:]]*")v?[^"]*"|\\1{new_version}"|;s|(version:[[:space:]]*)v?[0-9][^ "]*|\\1{new_version}|'
    )
    return f"sed -i -E {shlex.quote(expression)} {qf}"


def _crowdsec_key_cmd(project_dir: str) -> str:
    """
    Generate the Traefik bouncer key once CrowdSec is up, write it into the dynamic
    configuration, and restart Traefik.
    """
    config_file = shlex.quote(f"{project_dir}/config/traefik/dynamic_config.yml")
    compose = _docker_compose_cmd(project_dir)
    return (
        f"if grep -q {shlex.quote(_CROWDSEC_KEY_PLACEHOLDER)} {config_file}; then "
        f"  for i in $(seq 1 30); do "
        f"    {compose} exec -T crowdsec cscli lapi status >/dev/null 2>&1 && break; "
        f"    sleep 5; "
        f"  done; "
        f"  key=$({compose} exec -T crowdsec cscli bouncers add traefik-bouncer -o raw) && "
        f'  sed -i "s|{_CROWDSEC_KEY_PLACEHOLDER}|$key|" {config_file} && '
        f"  {compose} restart traefik; "
        f"fi"
    )


def _logrotate_content(project_dir: str) -> str:
    """
    Return the logrotate rule for CrowdSec's Traefik access logs.
    """
    return (
        f"{project_dir}/config/traefik/logs/*.log {{\n"
        "    daily\n"
        "    rotate 3\n"
        "    compress\n"
        "    missingok\n"
        "    notifempty\n"
        "    copytruncate\n"
        "}\n"
    )


def _put_file(*, content: str, dest: str, mode: str):
    """
    Upload *content* without printing it: a StringIO source keeps secrets out of pyinfra's
    operation arguments.
    """
    yield from files.put._inner(
        src=io.StringIO(content),
        dest=dest,
        mode=mode,
        create_remote_dir=True,
    )


# ---------------------------------------------------------------------------
# Public deploys
# ---------------------------------------------------------------------------


@operation()
def pangolin_stack(
    project_dir: str | None = None,
    backup_dir: str | None = None,
    pangolin_version: str | None = None,
    gerbil_version: str | None = None,
    traefik_version: str | None = None,
    badger_version: str | None = None,
    crowdsec: bool | None = None,
    crowdsec_version: str | None = None,
    crowdsec_lapi_key: str | HiddenValue | None = None,
    health_check_timeout: int = 300,
    *,
    base_domain: str | None = None,
    dashboard_domain: str | None = None,
    letsencrypt_email: str | None = None,
    server_secret: str | HiddenValue | None = None,
):
    """
    Install or converge a Pangolin server stack.

    On a fresh host, runs the Docker preflight, creates the project and config
    directories, renders the four core files (plus the CrowdSec files and
    logrotate rule when enabled), then runs ``pull``, ``up -d``, the bouncer-key
    step when needed, and the health check.

    On an already-installed host, delegates to :func:`update_pangolin_stack` with
    the explicitly requested versions only. The package defaults below are for a
    fresh install and never silently bump an existing stack.

    CrowdSec can only be enabled on a fresh install; an existing stack does not
    gain the service. ``crowdsec_lapi_key`` is likewise fresh-install only.

    + project_dir: directory containing ``docker-compose.yml``; falls back to
      ``host.data["pangolin_project_dir"]``, then ``/opt/pangolin``
    + backup_dir: backup destination; falls back to
      ``host.data["pangolin_backup_dir"]``, then the project directory
    + pangolin_version: target Pangolin image tag (explicit upgrade on an existing stack)
    + gerbil_version: target Gerbil image tag (explicit upgrade)
    + traefik_version: target Traefik image tag (explicit upgrade)
    + badger_version: target Badger plugin version (explicit upgrade)
    + crowdsec: include CrowdSec on a fresh install; falls back to
      ``host.data["pangolin_crowdsec"]``
    + crowdsec_version: CrowdSec image tag; setting it alone enables CrowdSec;
      falls back to ``host.data["pangolin_crowdsec_version"]``
    + crowdsec_lapi_key: bouncer key; when absent it is generated after the first
      start and preserved in ``dynamic_config.yml``
    + health_check_timeout: seconds to wait for containers after each change
    + base_domain: domain under which resources are published (fresh install)
    + dashboard_domain: dashboard hostname (fresh install)
    + letsencrypt_email: ACME account email (fresh install)
    + server_secret: ``server.secret`` for ``config.yml`` (fresh install); accepts
      ``HiddenValue``
    """
    project_dir = project_dir or host.data.get("pangolin_project_dir") or DEFAULT_PANGOLIN_PROJECT_DIR
    backup_dir = backup_dir or host.data.get("pangolin_backup_dir")

    resolved_pangolin = _resolve_version(pangolin_version, "pangolin_version", DEFAULT_PANGOLIN_VERSION)
    resolved_gerbil = _resolve_version(gerbil_version, "pangolin_gerbil_version", DEFAULT_GERBIL_VERSION)
    resolved_traefik = _resolve_version(traefik_version, "pangolin_traefik_version", DEFAULT_TRAEFIK_VERSION)
    resolved_badger = _resolve_version(badger_version, "pangolin_badger_version", DEFAULT_BADGER_VERSION)

    resolved_crowdsec = _resolve_bool(crowdsec, "pangolin_crowdsec", False) or bool(
        _resolve_setting(crowdsec_version, "pangolin_crowdsec_version")
    )
    resolved_crowdsec_version = (
        _resolve_version(crowdsec_version, "pangolin_crowdsec_version", DEFAULT_CROWDSEC_VERSION)
        if resolved_crowdsec
        else None
    )
    resolved_crowdsec_key = _resolve_setting(crowdsec_lapi_key, "pangolin_crowdsec_lapi_key")

    current_compose: dict[str, str] = host.get_fact(PangolinComposeVersions, project_dir=project_dir)

    if current_compose:
        # Already installed: only explicit requests are upgrades. The defaults
        # above are for a fresh install, never for silently bumping an existing
        # stack to the versions this package happens to ship.
        explicit: dict[str, str] = {}
        for service, value, data_key in [
            ("pangolin", pangolin_version, "pangolin_version"),
            ("gerbil", gerbil_version, "pangolin_gerbil_version"),
            ("traefik", traefik_version, "pangolin_traefik_version"),
            ("badger", badger_version, "pangolin_badger_version"),
        ]:
            target = _resolve_setting(value, data_key)
            if target is not None:
                explicit[service] = str(target)
        if resolved_crowdsec:
            crowdsec_target = _resolve_setting(crowdsec_version, "pangolin_crowdsec_version")
            if crowdsec_target is not None:
                explicit["crowdsec"] = str(crowdsec_target)
        yield from update_pangolin_stack._inner(
            project_dir=project_dir,
            backup_dir=backup_dir,
            target_versions=explicit or None,
            health_check_timeout=health_check_timeout,
        )
        return

    # ------------------------------------------------------------------
    # Initial install — render the official configuration tree
    # ------------------------------------------------------------------
    resolved_base = _resolve_setting(base_domain, "pangolin_base_domain")
    resolved_dashboard = _resolve_setting(dashboard_domain, "pangolin_dashboard_domain")
    resolved_email = _resolve_setting(letsencrypt_email, "pangolin_letsencrypt_email")
    resolved_secret = _resolve_setting(server_secret, "pangolin_server_secret")

    missing = [
        name
        for name, value in [
            ("base_domain", resolved_base),
            ("dashboard_domain", resolved_dashboard),
            ("letsencrypt_email", resolved_email),
            ("server_secret", resolved_secret),
        ]
        if value is None
    ]
    if missing:
        raise OperationError(
            f"Missing Pangolin install settings: {', '.join(missing)}. "
            "Provide them as arguments or through host.data['pangolin_*']."
        )

    yield from files.directory._inner(path=project_dir, present=True)
    managed_dirs = ["config", "config/db", "config/letsencrypt", "config/traefik", "config/traefik/logs"]
    if resolved_crowdsec:
        managed_dirs += ["config/crowdsec", "config/crowdsec/db", "config/crowdsec/acquis.d"]
    for directory in managed_dirs:
        yield from files.directory._inner(path=f"{project_dir}/{directory}", present=True)

    yield _docker_preflight_cmd()

    yield from _put_file(
        content=render_compose(
            pangolin_version=resolved_pangolin,
            gerbil_version=resolved_gerbil,
            traefik_version=resolved_traefik,
            crowdsec=resolved_crowdsec,
            crowdsec_version=resolved_crowdsec_version,
        ),
        dest=f"{project_dir}/docker-compose.yml",
        mode="0644",
    )

    rendered_configs = render_config_files(
        base_domain=str(resolved_base),
        dashboard_domain=str(resolved_dashboard),
        letsencrypt_email=str(resolved_email),
        server_secret=unmask(resolved_secret),
        badger_version=resolved_badger,
        crowdsec=resolved_crowdsec,
        crowdsec_lapi_key=unmask(resolved_crowdsec_key) if resolved_crowdsec_key is not None else None,
    )
    for relative_path, content in rendered_configs.items():
        mode = "0640" if relative_path == "config/config.yml" else "0644"
        yield from _put_file(content=content, dest=f"{project_dir}/{relative_path}", mode=mode)

    if resolved_crowdsec:
        yield from _put_file(
            content=_logrotate_content(project_dir),
            dest="/etc/logrotate.d/pangolin-traefik",
            mode="0644",
        )

    compose = _docker_compose_cmd(project_dir)
    yield f"{compose} pull"
    yield f"{compose} up -d"

    # Generate the bouncer key before the health check: Traefik is restarted
    # with the real key, then the health check sees the final state.
    if resolved_crowdsec and resolved_crowdsec_key is None:
        yield _crowdsec_key_cmd(project_dir)

    yield _health_check_cmd(project_dir, timeout_seconds=health_check_timeout)


@operation()
def update_pangolin_stack(
    project_dir: str | None = None,
    backup_dir: str | None = None,
    target_versions: dict[str, str] | None = None,
    health_check_timeout: int = 300,
    stepwise: bool = True,
):
    """
    Upgrade a Pangolin server stack managed with Docker Compose.

    Each service with an explicit target steps through the release tags it can
    discover, one minor band at a time, when *stepwise* is true. Discovery failure
    or a missing intermediate tag falls back to a direct jump. Each round re-renders
    ``docker-compose.yml``, updates the Badger version when needed, and runs
    ``down → pull → up -d`` plus a health check.

    The compose file is fully managed: manual edits are lost on the next round, and
    a compose file containing services outside ``{pangolin, gerbil, traefik,
    crowdsec}`` fails with ``OperationError``. A backup is written only when at
    least one round exists; ``config/config.yml``, ``config/db/``,
    ``config/letsencrypt/`` and an existing bouncer key are preserved.

    + project_dir: directory containing ``docker-compose.yml``; falls back to
      ``host.data["pangolin_project_dir"]``, then ``/opt/pangolin``
    + backup_dir: backup destination; falls back to
      ``host.data["pangolin_backup_dir"]``, then the project directory
    + target_versions: ``{service: version}``; services absent stay at their
      current tag. ``badger`` is updated in ``traefik_config.yml``. The operation
      does not read ``pangolin_version``-style keys from ``host.data``.
    + health_check_timeout: seconds to wait after each round
    + stepwise: walk discovered minor bands instead of jumping directly
    """
    project_dir = project_dir or host.data.get("pangolin_project_dir") or DEFAULT_PANGOLIN_PROJECT_DIR
    backup_dir = backup_dir or host.data.get("pangolin_backup_dir")
    targets = dict(target_versions or {})

    current_compose: dict[str, str] = host.get_fact(PangolinComposeVersions, project_dir=project_dir)
    current_badger: str | None = host.get_fact(PangolinBadgerVersion, project_dir=project_dir)

    if not current_compose:
        host.noop(f"No docker-compose.yml found at {project_dir}/docker-compose.yml")
        return

    # The template owns these four services. Re-rendering a compose that also
    # carries postgres/redis (the enterprise or HA layouts) would silently drop
    # them, so stop and let the operator extend the template instead.
    managed_services = {"pangolin", "gerbil", "traefik", "crowdsec"}
    unmanaged = sorted(set(current_compose) - managed_services)
    if unmanaged:
        raise OperationError(
            "docker-compose.yml contains services this package does not manage: "
            f"{', '.join(unmanaged)}. Extend the template or update the file manually."
        )

    # service_key -> [v1, ..., target]
    upgrade_paths: dict[str, list[str]] = {}

    for service_key, current_tag in current_compose.items():
        target_tag = targets.get(service_key)
        if target_tag is None or target_tag == current_tag or "latest" in (target_tag, current_tag):
            continue

        if stepwise:
            try:
                available = resolve_available_versions(service_key)
            except Exception:
                available = []
        else:
            available = []

        path = compute_upgrade_path(current_tag, available, target=target_tag) if available else [target_tag]
        if path:
            upgrade_paths[service_key] = path

    # Badger lives in traefik_config.yml, not in docker-compose.yml.
    target_badger = targets.get("badger")
    if target_badger is not None and current_badger is not None and target_badger != current_badger:
        if stepwise:
            try:
                available = resolve_available_versions("badger")
            except Exception:
                available = []
        else:
            available = []

        badger_path = (
            compute_upgrade_path(current_badger, available, target=target_badger) if available else [target_badger]
        )
        if badger_path:
            upgrade_paths["badger"] = badger_path

    if not upgrade_paths:
        host.noop("Pangolin stack is already up to date")
        return

    yield _backup_cmd(project_dir, backup_dir)

    max_rounds = max(len(path) for path in upgrade_paths.values())
    compose = _docker_compose_cmd(project_dir)
    round_versions = dict(current_compose)

    for round_index in range(max_rounds):
        round_updates = {
            service: path[round_index] for service, path in upgrade_paths.items() if round_index < len(path)
        }
        if not round_updates:
            continue

        for service, version in round_updates.items():
            if service != "badger" and service in round_versions:
                round_versions[service] = version

        yield from _put_file(
            content=render_compose(
                pangolin_version=round_versions.get("pangolin", targets.get("pangolin", DEFAULT_PANGOLIN_VERSION)),
                gerbil_version=round_versions.get("gerbil", targets.get("gerbil", DEFAULT_GERBIL_VERSION)),
                traefik_version=round_versions.get("traefik", targets.get("traefik", DEFAULT_TRAEFIK_VERSION)),
                crowdsec="crowdsec" in round_versions,
                crowdsec_version=round_versions.get("crowdsec"),
            ),
            dest=f"{project_dir}/docker-compose.yml",
            mode="0644",
        )

        if "badger" in round_updates:
            yield _sed_badger_version(
                f"{project_dir}/config/traefik/traefik_config.yml",
                round_updates["badger"],
            )

        yield f"{compose} down"
        yield f"{compose} pull"
        yield f"{compose} up -d"
        yield _health_check_cmd(project_dir, timeout_seconds=health_check_timeout)
