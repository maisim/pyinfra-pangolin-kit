"""
Compatibility facade re-exporting the public Newt and Pangolin API surface.
"""

from pyinfra_pangolin_kit.deploy import (
    DEFAULTS,
    ensure_newt_container_service,
    ensure_newt_runtime,
    ensure_newt_systemd_service,
    fix_newt_permissions,
    install_newt_binary,
    pangolin_newt,
    write_blueprint,
)
from pyinfra_pangolin_kit.facts import NewtVersion, PangolinBadgerVersion, PangolinComposeVersions
from pyinfra_pangolin_kit.models import (
    DEFAULT_NEWT_BINARY_PATH,
    DEFAULT_NEWT_BINARY_STATE_DIR,
    DEFAULT_NEWT_BLUEPRINT_PATH,
    DEFAULT_NEWT_COMPOSE_PATH,
    DEFAULT_NEWT_CONFIG_PATH,
    DEFAULT_NEWT_CONTAINER_NAME,
    DEFAULT_NEWT_ENV_PATH,
    DEFAULT_NEWT_IMAGE,
    DEFAULT_NEWT_LOG_LEVEL,
    DEFAULT_NEWT_MODE,
    DEFAULT_NEWT_SERVICE_NAME,
    DEFAULT_NEWT_VERSION,
    DEFAULT_NEWT_WORKDIR,
    DEFAULT_PANGOLIN_PROJECT_DIR,
    MINIMAL_BLUEPRINT,
    NewtRuntimeConfig,
    unmask,
)
from pyinfra_pangolin_kit.operations import (
    compose_newt,
    newt_binary,
    pangolin_blueprint,
    pangolin_domain,
    pangolin_http_resource,
    pangolin_resource,
    pangolin_site,
    pangolin_target,
)
from pyinfra_pangolin_kit.renderers import (
    render_newt_compose_yaml,
    render_newt_config_json,
    render_newt_env,
    render_newt_service_yaml,
    render_newt_systemd_unit,
)
from pyinfra_pangolin_kit.server import pangolin_stack, update_pangolin_stack
from pyinfra_pangolin_kit.versions import (
    Version,
    compute_upgrade_path,
    fetch_docker_hub_versions,
    fetch_github_release_versions,
    resolve_available_versions,
)

__all__ = [
    "DEFAULTS",
    "DEFAULT_NEWT_BINARY_PATH",
    "DEFAULT_NEWT_BINARY_STATE_DIR",
    "DEFAULT_NEWT_BLUEPRINT_PATH",
    "DEFAULT_NEWT_COMPOSE_PATH",
    "DEFAULT_NEWT_CONFIG_PATH",
    "DEFAULT_NEWT_CONTAINER_NAME",
    "DEFAULT_NEWT_ENV_PATH",
    "DEFAULT_NEWT_IMAGE",
    "DEFAULT_NEWT_LOG_LEVEL",
    "DEFAULT_NEWT_MODE",
    "DEFAULT_NEWT_SERVICE_NAME",
    "DEFAULT_NEWT_VERSION",
    "DEFAULT_NEWT_WORKDIR",
    "MINIMAL_BLUEPRINT",
    "NewtRuntimeConfig",
    "NewtVersion",
    "unmask",
    "ensure_newt_container_service",
    "ensure_newt_runtime",
    "ensure_newt_systemd_service",
    "fix_newt_permissions",
    "install_newt_binary",
    "newt_binary",
    "render_newt_compose_yaml",
    "render_newt_config_json",
    "render_newt_env",
    "render_newt_systemd_unit",
    "write_blueprint",
    # server
    "pangolin_stack",
    "update_pangolin_stack",
    # versions
    "Version",
    "compute_upgrade_path",
    "fetch_docker_hub_versions",
    "fetch_github_release_versions",
    "resolve_available_versions",
    # facts (new)
    "PangolinComposeVersions",
    "PangolinBadgerVersion",
    # models (new)
    "DEFAULT_PANGOLIN_PROJECT_DIR",
    # pangolin API operations
    "pangolin_site",
    "pangolin_resource",
    "pangolin_http_resource",
    "pangolin_target",
    "pangolin_domain",
    "pangolin_blueprint",
    "pangolin_newt",
    "compose_newt",
    "render_newt_service_yaml",
]
