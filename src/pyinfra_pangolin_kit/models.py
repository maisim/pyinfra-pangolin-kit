"""
Defaults and data structures shared by the Newt and Pangolin server helpers.

The ``DEFAULT_*`` constants are fallbacks, not policy: every operation accepts an explicit
value and reads ``host.data`` before falling back to them.
"""

from __future__ import annotations

from dataclasses import dataclass

from pyinfra.api import HiddenValue

DEFAULT_NEWT_VERSION = "1.10.4"
DEFAULT_NEWT_MODE = "container"
DEFAULT_NEWT_BINARY_PATH = "/usr/local/bin/newt"
DEFAULT_NEWT_ENV_PATH = "/etc/newt/newt.env"
DEFAULT_NEWT_CONFIG_PATH = "/etc/newt/config.json"
DEFAULT_NEWT_BLUEPRINT_PATH = "/etc/newt/blueprint.yaml"
DEFAULT_NEWT_COMPOSE_PATH = "/etc/newt/docker-compose.yml"
DEFAULT_NEWT_CONTAINER_NAME = "newt"
DEFAULT_NEWT_LOG_LEVEL = "INFO"
DEFAULT_NEWT_WORKDIR = "/etc/newt"
DEFAULT_NEWT_IMAGE = "fosrl/newt"
DEFAULT_NEWT_SERVICE_NAME = "newt"
DEFAULT_NEWT_BINARY_STATE_DIR = "/var/lib/newt"
MINIMAL_BLUEPRINT = "public-resources: {}\nprivate-resources: {}\n"

DEFAULT_PANGOLIN_PROJECT_DIR = "/opt/pangolin"

# Component versions shipped by the Pangolin 1.26.0 release. They are only
# defaults: the inventory (host.data) or the operation arguments override them.
DEFAULT_PANGOLIN_VERSION = "1.26.0"
DEFAULT_GERBIL_VERSION = "1.6.0"
DEFAULT_TRAEFIK_VERSION = "v3.7.16"
DEFAULT_BADGER_VERSION = "v1.8.0"
DEFAULT_CROWDSEC_VERSION = "1.8.2"
DEFAULT_CROWDSEC_PLUGIN_VERSION = "v1.8.1"


def unmask(value: str | HiddenValue) -> str:
    """
    Return the real value of an argument the caller may have wrapped in
    :class:`HiddenValue`.

    pyinfra prints an operation's arguments — in the "Detected changes" table, and in the repr of a
    :class:`~pyinfra.api.FunctionCommand` when one fails — so a bearer token or a tunnel secret
    passed as a plain string ends up in the terminal and in whatever collects that output. Callers
    wrap it; this is where it comes back out. Accepting either keeps a caller with nothing to hide
    from having to care.
    """
    return value.unmask() if isinstance(value, HiddenValue) else value


@dataclass(frozen=True)
class NewtRuntimeConfig:
    """
    Frozen, fully resolved Newt runtime settings consumed by the renderers.

    The service and container defaults are independent paths; setting ``newt_workdir``
    does not move the env/config/blueprint files.
    """

    pangolin_endpoint: str
    newt_id: str
    newt_secret: str
    newt_mode: str
    newt_version: str
    newt_binary_path: str
    newt_env_path: str
    newt_config_path: str
    newt_blueprint_path: str
    newt_compose_path: str
    newt_container_name: str
    newt_log_level: str
    newt_docker_socket: str | None
    newt_enforce_network_validation: bool
    newt_health_file: str | None
    newt_updown_script: str | None
    newt_networks: tuple[str, ...]
    newt_workdir: str
    newt_service_name: str
    newt_binary_state_dir: str
    newt_target_network: str | None = None
    newt_target_services: tuple[str, ...] = ()
