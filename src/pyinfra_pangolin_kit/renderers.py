"""
Pure renderers for the Newt configuration, environment, unit and compose files.

No I/O: callers decide where and with which mode to write the result. Note that
``render_newt_config_json`` returns the Newt secret in plaintext; write it mode 0600.
"""

from __future__ import annotations

import json
from string import Template
from typing import Any

import yaml

from pyinfra_pangolin_kit.models import DEFAULT_NEWT_IMAGE, NewtRuntimeConfig


def _stringify_bool(value: bool) -> str:
    return "true" if value else "false"


def _docker_socket_mount_source(value: str | None) -> str | None:
    if value is None or not value.startswith("unix://"):
        return None
    return value.removeprefix("unix://")


# ---------------------------------------------------------------------------
# Templates for simple text-based config files (using string.Template)
# ---------------------------------------------------------------------------

NEW_ENV_TEMPLATE = Template(
    "BLUEPRINT_FILE=${blueprint_path}\n"
    "CONFIG_FILE=${config_path}\n"
    "LOG_LEVEL=${log_level}\n"
    "${docker_socket}${docker_enforce_validation}${health_file}${updown_script}"
)

SYSTEMD_UNIT_TEMPLATE = Template("""\
[Unit]
Description=Newt tunnel client for Pangolin
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=${workdir}
EnvironmentFile=${env_path}
ExecStart=${binary_path}
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
""")


# ---------------------------------------------------------------------------
# Renderers
# ---------------------------------------------------------------------------


def render_newt_env(config: NewtRuntimeConfig) -> str:
    """
    Render the Newt environment file.

    + config: the Newt runtime configuration.
    """
    docker_socket = f"DOCKER_SOCKET={config.newt_docker_socket}\n" if config.newt_docker_socket is not None else ""
    docker_enforce_validation = (
        f"DOCKER_ENFORCE_NETWORK_VALIDATION={_stringify_bool(config.newt_enforce_network_validation)}\n"
        if config.newt_docker_socket is not None
        else ""
    )
    health_file = f"HEALTH_FILE={config.newt_health_file}\n" if config.newt_health_file is not None else ""
    updown_script = f"UPDOWN_SCRIPT={config.newt_updown_script}\n" if config.newt_updown_script is not None else ""

    return NEW_ENV_TEMPLATE.substitute(
        blueprint_path=config.newt_blueprint_path,
        config_path=config.newt_config_path,
        log_level=config.newt_log_level,
        docker_socket=docker_socket,
        docker_enforce_validation=docker_enforce_validation,
        health_file=health_file,
        updown_script=updown_script,
    )


def render_newt_config_json(config: NewtRuntimeConfig) -> str:
    """
    Render the Newt config JSON, including the secret in plaintext; callers write mode
    0600.
    """
    payload = {
        "endpoint": config.pangolin_endpoint,
        "id": config.newt_id,
        "secret": config.newt_secret,
    }
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def render_newt_systemd_unit(config: NewtRuntimeConfig) -> str:
    """
    Render the systemd unit file for Newt.

    + config: the Newt runtime configuration.
    """
    return SYSTEMD_UNIT_TEMPLATE.substitute(
        workdir=config.newt_workdir,
        env_path=config.newt_env_path,
        binary_path=config.newt_binary_path,
    )


def render_newt_service_yaml(config: NewtRuntimeConfig) -> str:
    """
    Return the YAML fragment for the Newt service only (without the top-level
    ``services:`` key), suitable for appending to an existing ``docker-compose.yml``.

    Uses ``yaml.safe_dump()`` for automatic escaping and validation.

    + config: the Newt runtime configuration.
    """
    service: dict[str, Any] = {
        "image": f"{DEFAULT_NEWT_IMAGE}:{config.newt_version}",
        "container_name": config.newt_container_name,
        "restart": "unless-stopped",
        "env_file": config.newt_env_path,
        "volumes": [
            f"{config.newt_config_path}:{config.newt_config_path}:ro",
            f"{config.newt_blueprint_path}:{config.newt_blueprint_path}:ro",
        ],
    }

    # Docker socket volume
    socket_mount = _docker_socket_mount_source(config.newt_docker_socket)
    if socket_mount is not None:
        service["volumes"].append(f"{socket_mount}:{socket_mount}:ro")

    # Up/down script volume
    if config.newt_updown_script is not None:
        service["volumes"].append(f"{config.newt_updown_script}:{config.newt_updown_script}:ro")

    # Networks
    if config.newt_networks:
        service["networks"] = list(config.newt_networks)

    # Health check
    if config.newt_health_file is not None:
        service["healthcheck"] = {
            "test": ["CMD-SHELL", f"test -f {config.newt_health_file}"],
            "interval": "15s",
            "timeout": "5s",
            "retries": 3,
        }

    # Render to YAML: returns "newt:\n  image: ...\n"
    return yaml.safe_dump({config.newt_container_name: service}, default_flow_style=False, sort_keys=False)


def render_newt_compose_yaml(config: NewtRuntimeConfig) -> str:
    """
    Render a complete docker-compose.yml for Newt (standalone stack).

    Uses ``yaml.safe_dump()`` for automatic escaping and validation.

    + config: the Newt runtime configuration.
    """
    service: dict[str, Any] = {
        "image": f"{DEFAULT_NEWT_IMAGE}:{config.newt_version}",
        "container_name": config.newt_container_name,
        "restart": "unless-stopped",
        "env_file": config.newt_env_path,
        "volumes": [
            f"{config.newt_config_path}:{config.newt_config_path}:ro",
            f"{config.newt_blueprint_path}:{config.newt_blueprint_path}:ro",
        ],
    }

    # Docker socket volume
    socket_mount = _docker_socket_mount_source(config.newt_docker_socket)
    if socket_mount is not None:
        service["volumes"].append(f"{socket_mount}:{socket_mount}:ro")

    # Up/down script volume
    if config.newt_updown_script is not None:
        service["volumes"].append(f"{config.newt_updown_script}:{config.newt_updown_script}:ro")

    # Health check
    if config.newt_health_file is not None:
        service["healthcheck"] = {
            "test": ["CMD-SHELL", f"test -f {config.newt_health_file}"],
            "interval": "15s",
            "timeout": "5s",
            "retries": 3,
        }

    compose: dict[str, Any] = {"services": {config.newt_container_name: service}}

    # External networks
    if config.newt_networks:
        compose["networks"] = {network: {"external": True, "name": network} for network in config.newt_networks}

    return yaml.safe_dump(compose, default_flow_style=False, sort_keys=False)
