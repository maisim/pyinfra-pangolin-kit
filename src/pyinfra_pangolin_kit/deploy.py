"""
Newt runtime and Pangolin site deploys.

Public entry points:

- ``ensure_newt_runtime`` converges the Newt agent on a host, in systemd or
  container mode.
- ``pangolin_newt`` creates or looks up the Pangolin site, then delegates the
  host work to ``ensure_newt_runtime``.

Settings resolve explicit argument → ``host.data`` → ``DEFAULTS``. ``newt_secret``
accepts a ``HiddenValue``; the deploy unmasks it before writing the config files.
"""

from __future__ import annotations

import shlex
from pathlib import PurePosixPath
from typing import Iterable, Mapping, TypedDict, cast

from pyinfra import host
from pyinfra.api import HiddenValue, deploy
from pyinfra.operations import files, server, systemd

from pyinfra_pangolin_kit.models import (
    DEFAULT_NEWT_BINARY_PATH,
    DEFAULT_NEWT_BINARY_STATE_DIR,
    DEFAULT_NEWT_BLUEPRINT_PATH,
    DEFAULT_NEWT_COMPOSE_PATH,
    DEFAULT_NEWT_CONFIG_PATH,
    DEFAULT_NEWT_CONTAINER_NAME,
    DEFAULT_NEWT_ENV_PATH,
    DEFAULT_NEWT_LOG_LEVEL,
    DEFAULT_NEWT_MODE,
    DEFAULT_NEWT_SERVICE_NAME,
    DEFAULT_NEWT_VERSION,
    DEFAULT_NEWT_WORKDIR,
    MINIMAL_BLUEPRINT,
    NewtRuntimeConfig,
    unmask,
)
from pyinfra_pangolin_kit.operations import newt_binary
from pyinfra_pangolin_kit.renderers import (
    render_newt_compose_yaml,
    render_newt_config_json,
    render_newt_env,
    render_newt_systemd_unit,
)

DEFAULTS: dict[str, object] = {
    "pangolin_endpoint": None,
    "newt_id": None,
    "newt_secret": None,
    "newt_mode": DEFAULT_NEWT_MODE,
    "newt_version": DEFAULT_NEWT_VERSION,
    "newt_binary_path": DEFAULT_NEWT_BINARY_PATH,
    "newt_env_path": DEFAULT_NEWT_ENV_PATH,
    "newt_blueprint_path": DEFAULT_NEWT_BLUEPRINT_PATH,
    "newt_config_path": DEFAULT_NEWT_CONFIG_PATH,
    "newt_compose_path": DEFAULT_NEWT_COMPOSE_PATH,
    "newt_container_name": DEFAULT_NEWT_CONTAINER_NAME,
    "newt_log_level": DEFAULT_NEWT_LOG_LEVEL,
    "newt_docker_socket": None,
    "newt_enforce_network_validation": False,
    "newt_health_file": None,
    "newt_updown_script": None,
    "newt_networks": (),
    "newt_workdir": DEFAULT_NEWT_WORKDIR,
    "newt_service_name": DEFAULT_NEWT_SERVICE_NAME,
    "newt_binary_state_dir": DEFAULT_NEWT_BINARY_STATE_DIR,
    "newt_target_network": None,
    "newt_target_services": None,
}


def _build_compose_project_command(
    *,
    compose_path: str,
    project_name: str,
    services: tuple[str, ...] = (),
    present: bool = True,
    pull: bool = True,
) -> str:
    """
    Return the shell command that brings a compose project up or down (v2/v1 fallback).
    """
    quoted_compose_path = shlex.quote(compose_path)
    quoted_project_name = shlex.quote(project_name)
    service_suffix = f" {' '.join(shlex.quote(service) for service in services)}" if services else ""

    if present:
        pull_command = (
            f"docker compose -f {quoted_compose_path} --project-name {quoted_project_name} "
            f"pull{service_suffix} || true; "
            if pull
            else ""
        )
        legacy_pull_command = (
            f"docker-compose -f {quoted_compose_path} --project-name {quoted_project_name} "
            f"pull{service_suffix} || true; "
            if pull
            else ""
        )
        return (
            "if docker compose version >/dev/null 2>&1; then "
            f"{pull_command}"
            f"docker compose -f {quoted_compose_path} --project-name {quoted_project_name} "
            f"up -d --remove-orphans{service_suffix}; "
            "else "
            f"{legacy_pull_command}"
            f"docker-compose -f {quoted_compose_path} --project-name {quoted_project_name} "
            f"up -d --remove-orphans{service_suffix}; "
            "fi"
        )

    return f"docker compose -f {quoted_compose_path} --project-name {quoted_project_name} down --remove-orphans; "


def _coerce_list(value: str | Iterable[str] | None) -> tuple[str, ...]:
    """
    Normalize a string or iterable into a de-duplicated tuple of names.
    """
    if value is None:
        return ()
    if isinstance(value, str):
        rendered = value.strip()
        return (rendered,) if rendered else ()

    items: list[str] = []
    for item in value:
        rendered = str(item).strip()
        if rendered and rendered not in items:
            items.append(rendered)
    return tuple(items)


def _normalize_docker_socket(value: str | None) -> str | None:
    """
    Normalize a Docker socket path: bare paths become ``unix://``, schemes pass through.
    """
    if value is None:
        return None

    rendered = value.strip()
    if not rendered:
        return None

    if "://" in rendered:
        return rendered
    return f"unix://{rendered}"


def _resolve_setting(value: object | None, key: str) -> object | None:
    """
    Resolve a setting: explicit argument, then ``host.data[key]``, then ``DEFAULTS``.
    """
    if value is not None:
        return value
    try:
        host_data = cast(Mapping[str, object], host.data)
    except AttributeError:
        host_data = {}
    return host_data.get(key, DEFAULTS.get(key))


class _NewtLayout(TypedDict):
    newt_service_name: str
    newt_binary_path: str
    newt_binary_state_dir: str
    newt_workdir: str
    newt_env_path: str
    newt_config_path: str
    newt_blueprint_path: str
    newt_compose_path: str
    newt_container_name: str


def _resolve_layout(
    *,
    newt_service_name: str | None = None,
    newt_binary_path: str | None = None,
    newt_binary_state_dir: str | None = None,
    newt_workdir: str | None = None,
    newt_env_path: str | None = None,
    newt_config_path: str | None = None,
    newt_blueprint_path: str | None = None,
    newt_compose_path: str | None = None,
    newt_container_name: str | None = None,
) -> _NewtLayout:
    """
    Resolve the Newt layout paths through the usual argument → host.data → default chain.

    Kept in one place so the removal path and the install path cannot drift.
    """
    return {
        "newt_service_name": str(_resolve_setting(newt_service_name, "newt_service_name") or DEFAULT_NEWT_SERVICE_NAME),
        "newt_binary_path": str(_resolve_setting(newt_binary_path, "newt_binary_path") or DEFAULT_NEWT_BINARY_PATH),
        "newt_binary_state_dir": str(
            _resolve_setting(newt_binary_state_dir, "newt_binary_state_dir") or DEFAULT_NEWT_BINARY_STATE_DIR
        ),
        "newt_workdir": str(_resolve_setting(newt_workdir, "newt_workdir") or DEFAULT_NEWT_WORKDIR),
        "newt_env_path": str(_resolve_setting(newt_env_path, "newt_env_path") or DEFAULT_NEWT_ENV_PATH),
        "newt_config_path": str(_resolve_setting(newt_config_path, "newt_config_path") or DEFAULT_NEWT_CONFIG_PATH),
        "newt_blueprint_path": str(
            _resolve_setting(newt_blueprint_path, "newt_blueprint_path") or DEFAULT_NEWT_BLUEPRINT_PATH
        ),
        "newt_compose_path": str(_resolve_setting(newt_compose_path, "newt_compose_path") or DEFAULT_NEWT_COMPOSE_PATH),
        "newt_container_name": str(
            _resolve_setting(newt_container_name, "newt_container_name") or DEFAULT_NEWT_CONTAINER_NAME
        ),
    }


def _build_runtime_config(
    *,
    pangolin_endpoint: str | None = None,
    newt_id: str | None = None,
    newt_secret: str | HiddenValue | None = None,
    newt_mode: str | None = None,
    newt_version: str | None = None,
    newt_binary_path: str | None = None,
    newt_env_path: str | None = None,
    newt_config_path: str | None = None,
    newt_blueprint_path: str | None = None,
    newt_compose_path: str | None = None,
    newt_container_name: str | None = None,
    newt_log_level: str | None = None,
    newt_docker_socket: str | None = None,
    newt_enforce_network_validation: bool | None = None,
    newt_health_file: str | None = None,
    newt_updown_script: str | None = None,
    newt_networks: str | Iterable[str] | None = None,
    newt_workdir: str | None = None,
    newt_service_name: str | None = None,
    newt_binary_state_dir: str | None = None,
    newt_target_network: str | None = None,
    newt_target_services: Iterable[str] | None = None,
) -> NewtRuntimeConfig:
    """
    Resolve and validate a ``NewtRuntimeConfig`` from arguments, host.data and defaults.
    """
    resolved_mode = str(_resolve_setting(newt_mode, "newt_mode") or DEFAULT_NEWT_MODE)
    if resolved_mode not in {"container", "systemd"}:
        raise ValueError(f"unsupported Newt mode '{resolved_mode}'")

    resolved_endpoint = _resolve_setting(pangolin_endpoint, "pangolin_endpoint")
    resolved_id = _resolve_setting(newt_id, "newt_id")
    resolved_secret = _resolve_setting(newt_secret, "newt_secret")
    if not resolved_endpoint:
        raise ValueError("pangolin_endpoint is required")
    if not resolved_id:
        raise ValueError("newt_id is required")
    if not resolved_secret:
        raise ValueError("newt_secret is required")

    resolved_networks = _coerce_list(cast(str | Iterable[str] | None, _resolve_setting(newt_networks, "newt_networks")))
    resolved_docker_socket = _normalize_docker_socket(
        cast(str | None, _resolve_setting(newt_docker_socket, "newt_docker_socket"))
    )

    if resolved_mode == "container" and not resolved_networks and not resolved_docker_socket:
        raise ValueError("container mode requires newt_networks or newt_docker_socket")

    resolved_config_path = str(_resolve_setting(newt_config_path, "newt_config_path") or DEFAULT_NEWT_CONFIG_PATH)
    resolved_blueprint_path = str(
        _resolve_setting(newt_blueprint_path, "newt_blueprint_path") or DEFAULT_NEWT_BLUEPRINT_PATH
    )

    return NewtRuntimeConfig(
        pangolin_endpoint=str(resolved_endpoint),
        newt_id=str(resolved_id),
        newt_secret=str(resolved_secret),
        newt_mode=resolved_mode,
        newt_version=str(_resolve_setting(newt_version, "newt_version") or DEFAULT_NEWT_VERSION),
        newt_binary_path=str(_resolve_setting(newt_binary_path, "newt_binary_path") or DEFAULT_NEWT_BINARY_PATH),
        newt_env_path=str(_resolve_setting(newt_env_path, "newt_env_path") or DEFAULT_NEWT_ENV_PATH),
        newt_config_path=resolved_config_path,
        newt_blueprint_path=resolved_blueprint_path,
        newt_compose_path=str(_resolve_setting(newt_compose_path, "newt_compose_path") or DEFAULT_NEWT_COMPOSE_PATH),
        newt_container_name=str(
            _resolve_setting(newt_container_name, "newt_container_name") or DEFAULT_NEWT_CONTAINER_NAME
        ),
        newt_log_level=str(_resolve_setting(newt_log_level, "newt_log_level") or DEFAULT_NEWT_LOG_LEVEL).upper(),
        newt_docker_socket=resolved_docker_socket,
        newt_enforce_network_validation=bool(
            _resolve_setting(
                newt_enforce_network_validation,
                "newt_enforce_network_validation",
            )
        ),
        newt_health_file=(
            str(resolved_health_file)
            if (resolved_health_file := _resolve_setting(newt_health_file, "newt_health_file"))
            else None
        ),
        newt_updown_script=(
            str(resolved_updown_script)
            if (resolved_updown_script := _resolve_setting(newt_updown_script, "newt_updown_script"))
            else None
        ),
        newt_networks=resolved_networks,
        newt_workdir=str(_resolve_setting(newt_workdir, "newt_workdir") or DEFAULT_NEWT_WORKDIR),
        newt_service_name=str(_resolve_setting(newt_service_name, "newt_service_name") or DEFAULT_NEWT_SERVICE_NAME),
        newt_binary_state_dir=str(
            _resolve_setting(newt_binary_state_dir, "newt_binary_state_dir") or DEFAULT_NEWT_BINARY_STATE_DIR
        ),
        newt_target_network=str(_resolve_setting(newt_target_network, "newt_target_network")) or None,
        newt_target_services=_coerce_list(
            cast(Iterable[str] | None, _resolve_setting(newt_target_services, "newt_target_services"))
        ),
    )


def _put_text_file(*, name: str, dest: str, content: str, mode: str = "0600") -> None:
    """
    Upload text from a StringIO so secrets stay out of pyinfra's operation arguments.
    """
    from io import StringIO

    files.put(
        name=name,
        src=StringIO(content),
        dest=dest,
        mode=mode,
    )


def newt_managed_dirs(config: NewtRuntimeConfig, *, include_compose_dir: bool = True) -> list[str]:
    """
    Return the directories the Newt runtime writes to, sorted.

    + config: an already built runtime config.
    + include_compose_dir: also include the compose file's parent. The standalone
      stack owns that directory; a compose file patched in place does not, and
      chmodding its parent would change a directory the operation does not own.
    """
    managed_dirs = {
        config.newt_workdir,
        str(PurePosixPath(config.newt_env_path).parent),
        str(PurePosixPath(config.newt_config_path).parent),
        str(PurePosixPath(config.newt_blueprint_path).parent),
    }
    if include_compose_dir:
        managed_dirs.add(str(PurePosixPath(config.newt_compose_path).parent))

    if config.newt_mode == "systemd":
        managed_dirs.add(config.newt_binary_state_dir)

    return sorted(managed_dirs)


def fix_newt_permissions(
    config: NewtRuntimeConfig | None = None,
    *,
    include_compose_dir: bool = True,
    **kwargs,
) -> NewtRuntimeConfig:
    """
    Ensure the directories Newt writes to exist, with restricted permissions.

    + config: an already built runtime config, when the caller has one.
    + include_compose_dir: also manage the compose file's parent. The standalone
      stack owns that directory; a compose file patched in place does not, and
      chmodding its parent would change a directory the operation does not own.
    """
    resolved = config or _build_runtime_config(**kwargs)

    for directory in newt_managed_dirs(resolved, include_compose_dir=include_compose_dir):
        files.directory(
            name=f"Ensure {directory} exists for Newt",
            path=directory,
            mode="0750",
        )

    return resolved


def write_blueprint(
    *,
    dest: str | None = None,
    blueprint_contents: str | None = None,
    blueprint_src: str | None = None,
    mode: str = "0640",
) -> str:
    """
    Write the local Newt blueprint and return its destination path.

    + dest: destination; falls back to ``host.data["newt_blueprint_path"]``
    + blueprint_contents: YAML string (mutually exclusive with *blueprint_src*)
    + blueprint_src: local file to upload
    + mode: file mode (0640)
    """
    if blueprint_contents and blueprint_src:
        raise ValueError("provide blueprint_contents or blueprint_src, not both")

    resolved_dest = dest or str(_resolve_setting(None, "newt_blueprint_path") or DEFAULT_NEWT_BLUEPRINT_PATH)

    if blueprint_src:
        files.put(
            name=f"Write blueprint to {resolved_dest}",
            src=blueprint_src,
            dest=resolved_dest,
            mode=mode,
        )
    else:
        _put_text_file(
            name=f"Write blueprint to {resolved_dest}",
            dest=resolved_dest,
            content=blueprint_contents or MINIMAL_BLUEPRINT,
            mode=mode,
        )

    return resolved_dest


def _remove_newt_runtime(
    *,
    newt_mode: str,
    newt_service_name: str | None = None,
    newt_binary_path: str | None = None,
    newt_binary_state_dir: str | None = None,
    newt_workdir: str | None = None,
    newt_env_path: str | None = None,
    newt_config_path: str | None = None,
    newt_blueprint_path: str | None = None,
    newt_compose_path: str | None = None,
    newt_container_name: str | None = None,
    remove_binary: bool = False,
) -> None:
    """
    Stop and remove the Newt runtime; the binary and state dir only when *remove_binary*.
    """
    layout = _resolve_layout(
        newt_service_name=newt_service_name,
        newt_binary_path=newt_binary_path,
        newt_binary_state_dir=newt_binary_state_dir,
        newt_workdir=newt_workdir,
        newt_env_path=newt_env_path,
        newt_config_path=newt_config_path,
        newt_blueprint_path=newt_blueprint_path,
        newt_compose_path=newt_compose_path,
        newt_container_name=newt_container_name,
    )
    newt_service_name = layout["newt_service_name"]
    newt_binary_path = layout["newt_binary_path"]
    newt_binary_state_dir = layout["newt_binary_state_dir"]
    newt_workdir = layout["newt_workdir"]
    newt_env_path = layout["newt_env_path"]
    newt_config_path = layout["newt_config_path"]
    newt_blueprint_path = layout["newt_blueprint_path"]
    newt_compose_path = layout["newt_compose_path"]
    newt_container_name = layout["newt_container_name"]

    if newt_mode == "systemd":
        systemd.service(
            name=f"Stop and disable {newt_service_name}",
            service=newt_service_name,
            running=False,
            enabled=False,
        )
        files.file(
            name=f"Remove {newt_service_name} systemd unit",
            path=f"/etc/systemd/system/{newt_service_name}.service",
            present=False,
        )
    else:
        server.shell(
            name=f"Stop and remove Newt container {newt_container_name}",
            commands=[
                _build_compose_project_command(
                    compose_path=newt_compose_path,
                    project_name=newt_container_name,
                    present=False,
                )
            ],
        )
        files.file(
            name=f"Remove Newt compose file {newt_compose_path}",
            path=newt_compose_path,
            present=False,
        )

    for path in (newt_env_path, newt_config_path, newt_blueprint_path):
        files.file(
            name=f"Remove Newt config file {path}",
            path=path,
            present=False,
        )

    files.directory(
        name=f"Remove Newt workdir {newt_workdir}",
        path=newt_workdir,
        present=False,
    )

    if remove_binary:
        newt_binary(
            name=f"Remove Newt binary {newt_binary_path}",
            version="",
            binary_path=newt_binary_path,
            state_dir=newt_binary_state_dir,
            present=False,
        )


def install_newt_binary(
    *,
    version: str | None = None,
    binary_path: str | None = None,
    state_dir: str | None = None,
) -> str:
    """
    Install the Newt binary and return its path; the settings resolve through host.data.
    """
    resolved_version = str(_resolve_setting(version, "newt_version") or DEFAULT_NEWT_VERSION)
    resolved_binary_path = str(_resolve_setting(binary_path, "newt_binary_path") or DEFAULT_NEWT_BINARY_PATH)
    resolved_state_dir = str(_resolve_setting(state_dir, "newt_binary_state_dir") or DEFAULT_NEWT_BINARY_STATE_DIR)

    newt_binary(
        name=f"Install Newt {resolved_version}",
        version=resolved_version,
        binary_path=resolved_binary_path,
        state_dir=resolved_state_dir,
    )
    return resolved_binary_path


def ensure_newt_systemd_service(config: NewtRuntimeConfig | None = None, **kwargs) -> NewtRuntimeConfig:
    """
    Converge the systemd-mode runtime: directories, binary, env/config and unit.
    """
    resolved = fix_newt_permissions(config, **kwargs)

    install_newt_binary(
        version=resolved.newt_version,
        binary_path=resolved.newt_binary_path,
        state_dir=resolved.newt_binary_state_dir,
    )

    _put_text_file(
        name=f"Write Newt env file to {resolved.newt_env_path}",
        dest=resolved.newt_env_path,
        content=render_newt_env(resolved),
        mode="0600",
    )
    _put_text_file(
        name=f"Write Newt config file to {resolved.newt_config_path}",
        dest=resolved.newt_config_path,
        content=render_newt_config_json(resolved),
        mode="0600",
    )
    _put_text_file(
        name="Install Newt systemd unit",
        dest=f"/etc/systemd/system/{resolved.newt_service_name}.service",
        content=render_newt_systemd_unit(resolved),
        mode="0644",
    )

    systemd.service(
        name=f"Enable and start {resolved.newt_service_name}",
        service=resolved.newt_service_name,
        running=True,
        enabled=True,
        daemon_reload=True,
    )

    return resolved


def ensure_newt_container_service(config: NewtRuntimeConfig | None = None, **kwargs) -> NewtRuntimeConfig:
    """
    Converge the container-mode runtime: files, external networks, then compose up.
    """
    resolved = fix_newt_permissions(config, **kwargs)

    _put_text_file(
        name=f"Write Newt env file to {resolved.newt_env_path}",
        dest=resolved.newt_env_path,
        content=render_newt_env(resolved),
        mode="0600",
    )
    _put_text_file(
        name=f"Write Newt config file to {resolved.newt_config_path}",
        dest=resolved.newt_config_path,
        content=render_newt_config_json(resolved),
        mode="0600",
    )
    _put_text_file(
        name=f"Write Newt compose file to {resolved.newt_compose_path}",
        dest=resolved.newt_compose_path,
        content=render_newt_compose_yaml(resolved),
        mode="0640",
    )

    server.shell(
        name="Validate Docker runtime for Newt container mode",
        commands=[
            "docker version >/dev/null 2>&1",
            "docker compose version >/dev/null 2>&1 || docker-compose version >/dev/null 2>&1",
        ],
    )

    # Ensure external networks exist before starting the compose stack
    for network in resolved.newt_networks:
        quoted_net = shlex.quote(network)
        server.shell(
            name=f"Ensure Docker network {network} exists",
            commands=[
                f"docker network inspect {quoted_net} >/dev/null 2>&1 || docker network create {quoted_net}",
            ],
        )

    server.shell(
        name=f"Run Newt container {resolved.newt_container_name}",
        commands=[
            _build_compose_project_command(
                compose_path=resolved.newt_compose_path,
                project_name=resolved.newt_container_name,
                services=(resolved.newt_container_name,),
                present=True,
                pull=True,
            )
        ],
    )

    return resolved


@deploy("Ensure Newt runtime", data_defaults=DEFAULTS)
def ensure_newt_runtime(
    *,
    pangolin_endpoint: str | None = None,
    newt_id: str | None = None,
    newt_secret: str | HiddenValue | None = None,
    newt_mode: str | None = None,
    newt_version: str | None = None,
    newt_binary_path: str | None = None,
    newt_env_path: str | None = None,
    newt_config_path: str | None = None,
    newt_blueprint_path: str | None = None,
    newt_compose_path: str | None = None,
    newt_container_name: str | None = None,
    newt_log_level: str | None = None,
    newt_docker_socket: str | None = None,
    newt_enforce_network_validation: bool | None = None,
    newt_health_file: str | None = None,
    newt_updown_script: str | None = None,
    newt_networks: str | Iterable[str] | None = None,
    newt_workdir: str | None = None,
    newt_service_name: str | None = None,
    newt_binary_state_dir: str | None = None,
    blueprint_contents: str | None = None,
    blueprint_src: str | None = None,
) -> None:
    """
    Ensure the Newt agent on the host and write its local blueprint.

    Every setting resolves explicit argument → ``host.data`` → package default.

    + pangolin_endpoint: Pangolin server endpoint (``wss://.../tunnel``)
    + newt_id: Newt site ID
    + newt_secret: site secret; accepts ``HiddenValue``
    + newt_mode: ``systemd`` or ``container``
    + newt_version: binary version in systemd mode, image tag in container mode
    + newt_networks: external networks to join in container mode; created if absent
    + newt_docker_socket: optional Docker socket; a bare path becomes ``unix://``
    + newt_enforce_network_validation: require the Docker socket and validate networks
    + newt_workdir: managed directory; it does not move the env/config/blueprint paths
    + newt_env_path / newt_config_path / newt_blueprint_path / newt_compose_path:
      explicit file locations
    + newt_container_name / newt_service_name / newt_binary_state_dir: runtime names
    + blueprint_contents / blueprint_src: local blueprint; a minimal empty one by default
    """
    # Whatever the caller wrapped it in, the config files need the real thing.
    newt_secret = unmask(newt_secret) if newt_secret else newt_secret

    config = _build_runtime_config(
        pangolin_endpoint=pangolin_endpoint,
        newt_id=newt_id,
        newt_secret=newt_secret,
        newt_mode=newt_mode,
        newt_version=newt_version,
        newt_binary_path=newt_binary_path,
        newt_env_path=newt_env_path,
        newt_config_path=newt_config_path,
        newt_blueprint_path=newt_blueprint_path,
        newt_compose_path=newt_compose_path,
        newt_container_name=newt_container_name,
        newt_log_level=newt_log_level,
        newt_docker_socket=newt_docker_socket,
        newt_enforce_network_validation=newt_enforce_network_validation,
        newt_health_file=newt_health_file,
        newt_updown_script=newt_updown_script,
        newt_networks=newt_networks,
        newt_workdir=newt_workdir,
        newt_service_name=newt_service_name,
        newt_binary_state_dir=newt_binary_state_dir,
    )

    fix_newt_permissions(config)
    write_blueprint(
        dest=config.newt_blueprint_path,
        blueprint_contents=blueprint_contents,
        blueprint_src=blueprint_src,
    )

    if config.newt_mode == "systemd":
        ensure_newt_systemd_service(config)
        return

    ensure_newt_container_service(config)


@deploy("Pangolin Newt site")
def pangolin_newt(
    pangolin_endpoint: str,
    pangolin_api_url: str,
    pangolin_api_key: str | HiddenValue,
    org_id: str,
    site_name: str,
    nice_id: str | None = None,
    *,
    present: bool = True,
    newt_mode: str | None = None,
    newt_version: str | None = None,
    newt_binary_path: str | None = None,
    newt_env_path: str | None = None,
    newt_config_path: str | None = None,
    newt_blueprint_path: str | None = None,
    newt_compose_path: str | None = None,
    newt_container_name: str | None = None,
    newt_log_level: str | None = None,
    newt_docker_socket: str | None = None,
    newt_enforce_network_validation: bool | None = None,
    newt_health_file: str | None = None,
    newt_updown_script: str | None = None,
    newt_networks: str | Iterable[str] | None = None,
    newt_workdir: str | None = None,
    newt_service_name: str | None = None,
    newt_binary_state_dir: str | None = None,
    blueprint_contents: str | None = None,
    blueprint_src: str | None = None,
) -> None:
    """
    Provision a Pangolin site via API, then install and configure Newt on the host.

    The site is looked up by display name and created if missing. That API call runs
    while the deploy is assembled (a ``--dry`` run can create a site). An existing
    site's secret is read from ``newt_config_path``, resolved through ``host.data``;
    when it cannot be recovered the deploy raises rather than recreating the site and
    orphaning its targets and resources.

    + pangolin_endpoint: Pangolin server base URL used by the Newt agent
    + pangolin_api_url: Pangolin Integration API base URL (e.g. https://api.example.com/v1)
    + pangolin_api_key: bearer token for the Integration API; accepts ``HiddenValue``
    + org_id: Pangolin organisation identifier
    + site_name: display name for the site; the lookup key
    + nice_id: accepted for compatibility; the API generates the site niceId and
      does not persist a caller-supplied value
    + present: when False, stop/remove the Newt runtime and delete the site. The
      binary and ``/var/lib/newt`` state directory are kept.
    + newt_mode, newt_version, newt_* : forwarded to :func:`ensure_newt_runtime`;
      see its docstring for the resolution order and the layout caveats.
    """
    from pangolin_client import PangolinClient
    from pyinfra.api import OperationError

    nice_id = nice_id or site_name
    newt_id: str | None = ""
    newt_secret: str = ""

    with PangolinClient(base_url=pangolin_api_url, api_key=unmask(pangolin_api_key)) as client:
        existing = client.get_site_by_name(org_id, site_name)

        if not present:
            _remove_newt_runtime(
                newt_mode=str(_resolve_setting(newt_mode, "newt_mode") or DEFAULT_NEWT_MODE),
                **_resolve_layout(
                    newt_service_name=newt_service_name,
                    newt_binary_path=newt_binary_path,
                    newt_binary_state_dir=newt_binary_state_dir,
                    newt_workdir=newt_workdir,
                    newt_env_path=newt_env_path,
                    newt_config_path=newt_config_path,
                    newt_blueprint_path=newt_blueprint_path,
                    newt_compose_path=newt_compose_path,
                    newt_container_name=newt_container_name,
                ),
            )
            if existing is not None:
                client.delete_site(existing.site_id)
            return

        if existing is not None:
            newt_id = existing.newt_id
            newt_secret = existing.secret or ""
            # list_sites may not include newtId; fetch full site details if missing
            if newt_id is None:
                full_site = client.get_site(existing.site_id)
                newt_id = full_site.newt_id
                newt_secret = full_site.secret or newt_secret
            if newt_id is None:
                raise OperationError(
                    f"Pangolin site {site_name!r} exists but has no newt_id (it may not be a Newt-type site)."
                )
            # API never returns the secret for existing sites; read from on-host config
            if not newt_secret:
                import json as _json

                from pyinfra.facts.files import File, FileContents

                resolved_config = str(
                    _resolve_setting(newt_config_path, "newt_config_path") or DEFAULT_NEWT_CONFIG_PATH
                )
                config_stat = host.get_fact(File, path=resolved_config)
                if config_stat:
                    config_lines = host.get_fact(FileContents, path=resolved_config)
                    if config_lines:
                        try:
                            config_data = _json.loads("\n".join(config_lines))
                            newt_secret = config_data.get("secret", "")
                        except (ValueError, KeyError):
                            pass
                if not newt_secret:
                    # Pangolin returns a site's secret once, at creation, so it is only ever
                    # recoverable from the config this deploy writes. Recreating the site would mint
                    # a new one and orphan every target and resource attached to the old — too much
                    # to do behind the operator's back because a read came back empty, whatever the
                    # reason. A transient API error must not cost a working tunnel.
                    raise OperationError(
                        f"Pangolin site {site_name!r} exists but its secret is not recoverable: the "
                        f"API does not return one for an existing site, and {resolved_config} does not "
                        "carry one either. Restore that file, or delete the site deliberately and run "
                        "again to have it recreated."
                    )

        if existing is None:
            site, _ = client.ensure_site(org_id, name=site_name, nice_id=nice_id)
            if site.newt_id is None or site.secret is None:
                raise OperationError(f"Pangolin site {site_name!r} was created but returned no newt_id/secret.")
            newt_id = site.newt_id
            newt_secret = site.secret

    ensure_newt_runtime(
        pangolin_endpoint=pangolin_endpoint,
        newt_id=newt_id,
        # The site's secret goes into the files either way; wrapping it keeps it out of the
        # arguments this call prints.
        newt_secret=HiddenValue(newt_secret),
        newt_mode=newt_mode,
        newt_version=newt_version,
        newt_binary_path=newt_binary_path,
        newt_env_path=newt_env_path,
        newt_config_path=newt_config_path,
        newt_blueprint_path=newt_blueprint_path,
        newt_compose_path=newt_compose_path,
        newt_container_name=newt_container_name,
        newt_log_level=newt_log_level,
        newt_docker_socket=newt_docker_socket,
        newt_enforce_network_validation=newt_enforce_network_validation,
        newt_health_file=newt_health_file,
        newt_updown_script=newt_updown_script,
        newt_networks=newt_networks,
        newt_workdir=newt_workdir,
        newt_service_name=newt_service_name,
        newt_binary_state_dir=newt_binary_state_dir,
        blueprint_contents=blueprint_contents,
        blueprint_src=blueprint_src,
    )
