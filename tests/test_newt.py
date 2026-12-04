from unittest.mock import MagicMock, patch

import pytest
from pyinfra.api import HiddenValue

from pyinfra_pangolin_kit.deploy import (
    _build_compose_project_command,
    _build_runtime_config,
    install_newt_binary,
    pangolin_newt,
)
from pyinfra_pangolin_kit.facts import NewtVersion
from pyinfra_pangolin_kit.newt import (
    DEFAULT_NEWT_BINARY_PATH,
    DEFAULT_NEWT_BINARY_STATE_DIR,
    DEFAULT_NEWT_COMPOSE_PATH,
    DEFAULT_NEWT_CONFIG_PATH,
    DEFAULT_NEWT_ENV_PATH,
    MINIMAL_BLUEPRINT,
    ensure_newt_container_service,
    ensure_newt_runtime,
    ensure_newt_systemd_service,
    render_newt_compose_yaml,
    render_newt_config_json,
    render_newt_env,
    render_newt_systemd_unit,
)
from pyinfra_pangolin_kit.operations import _build_install_newt_script


def make_config(**overrides):
    base = {
        "pangolin_endpoint": "https://pangolin.example.com",
        "newt_id": "site-123",
        "newt_secret": "super-secret",
        "newt_mode": "container",
        "newt_networks": ["acme_default"],
        "newt_docker_socket": "/var/run/docker.sock",
        "newt_enforce_network_validation": True,
        "newt_health_file": "/tmp/newt.healthy",
        "newt_log_level": "debug",
    }
    base.update(overrides)
    return _build_runtime_config(**base)


def test_render_newt_env_uses_config_file_and_optional_docker_flags():
    config = make_config()

    rendered = render_newt_env(config)

    assert f"CONFIG_FILE={DEFAULT_NEWT_CONFIG_PATH}" in rendered
    assert "LOG_LEVEL=DEBUG" in rendered
    assert "DOCKER_SOCKET=unix:///var/run/docker.sock" in rendered
    assert "DOCKER_ENFORCE_NETWORK_VALIDATION=true" in rendered
    assert "HEALTH_FILE=/tmp/newt.healthy" in rendered
    assert "NEWT_SECRET" not in rendered


def test_render_newt_config_json_contains_required_credentials():
    config = make_config()

    rendered = render_newt_config_json(config)

    assert '"endpoint": "https://pangolin.example.com"' in rendered
    assert '"id": "site-123"' in rendered
    assert '"secret": "super-secret"' in rendered


def test_render_newt_systemd_unit_uses_env_file_and_binary_path():
    config = make_config(newt_mode="systemd")

    rendered = render_newt_systemd_unit(config)

    assert f"EnvironmentFile={DEFAULT_NEWT_ENV_PATH}" in rendered
    assert f"ExecStart={DEFAULT_NEWT_BINARY_PATH}" in rendered
    assert "Restart=always" in rendered


def test_render_newt_compose_yaml_mounts_socket_and_networks():
    config = make_config()

    rendered = render_newt_compose_yaml(config)

    assert f"image: fosrl/newt:{config.newt_version}" in rendered
    assert "/var/run/docker.sock:/var/run/docker.sock:ro" in rendered
    assert "acme_default:" in rendered
    assert "external: true" in rendered
    assert "test -f /tmp/newt.healthy" in rendered


def test_render_newt_compose_yaml_skips_socket_mount_for_non_unix_socket():
    config = make_config(newt_docker_socket="tcp://docker-proxy.internal:2375")

    rendered = render_newt_compose_yaml(config)

    assert "DOCKER_SOCKET=tcp://docker-proxy.internal:2375" in render_newt_env(config)
    assert "/var/run/docker.sock:/var/run/docker.sock:ro" not in rendered


def test_build_runtime_config_rejects_unknown_modes():
    with pytest.raises(ValueError, match="unsupported Newt mode"):
        _build_runtime_config(
            pangolin_endpoint="https://pangolin.example.com",
            newt_id="site-123",
            newt_secret="super-secret",
            newt_mode="invalid",
        )


def test_build_runtime_config_requires_network_or_socket_in_container_mode():
    with pytest.raises(ValueError, match="container mode requires"):
        _build_runtime_config(
            pangolin_endpoint="https://pangolin.example.com",
            newt_id="site-123",
            newt_secret="super-secret",
            newt_mode="container",
        )


def test_build_runtime_config_keeps_explicit_runtime_layout():
    config = _build_runtime_config(
        pangolin_endpoint="https://pangolin.example.com",
        newt_id="site-123",
        newt_secret="super-secret",
        newt_mode="container",
        newt_networks=["acme-dev_default"],
        newt_workdir="/etc/newt/acme-dev",
        newt_env_path="/etc/newt/acme-dev/newt.env",
        newt_config_path="/etc/newt/acme-dev/config.json",
        newt_blueprint_path="/etc/newt/acme-dev/blueprint.yaml",
        newt_compose_path="/etc/newt/acme-dev/docker-compose.yml",
        newt_container_name="newt-acme-dev",
        newt_service_name="newt-acme-dev",
        newt_binary_state_dir="/var/lib/newt/acme-dev",
    )

    assert config.newt_workdir == "/etc/newt/acme-dev"
    assert config.newt_env_path == "/etc/newt/acme-dev/newt.env"
    assert config.newt_config_path == "/etc/newt/acme-dev/config.json"
    assert config.newt_blueprint_path == "/etc/newt/acme-dev/blueprint.yaml"
    assert config.newt_compose_path == "/etc/newt/acme-dev/docker-compose.yml"
    assert config.newt_container_name == "newt-acme-dev"
    assert config.newt_service_name == "newt-acme-dev"
    assert config.newt_binary_state_dir == "/var/lib/newt/acme-dev"
    assert config.newt_networks == ("acme-dev_default",)


def test_newt_version_fact_parses_semver_output():
    fact = NewtVersion()

    assert fact.process(["newt version 1.10.4\n"]) == "1.10.4"


def test_build_install_newt_script_uses_version_and_state_dir():
    rendered = _build_install_newt_script(
        version="1.10.4",
        binary_path="/usr/local/bin/newt",
        state_dir="/var/lib/newt/acme-dev",
    )

    assert "newt/releases/download/1.10.4" in rendered
    assert "/var/lib/newt/acme-dev" in rendered
    assert DEFAULT_NEWT_BINARY_PATH in rendered


def test_build_install_newt_script_quotes_the_version():
    """
    The version lands in a URL the shell reads, so it goes through the same quoting as the
    paths around it.

    It used to be interpolated bare, as the only value in this builder that was not.
    """
    rendered = _build_install_newt_script(version="1.10.4; id")
    curl_line = next(line for line in rendered.splitlines() if "curl -fsSL" in line)

    assert "'https://github.com/fosrl/newt/releases/download/1.10.4; id/'" in curl_line


def test_build_compose_project_command_supports_up_and_down_flows():
    up_command = _build_compose_project_command(
        compose_path="/etc/newt/docker-compose.yml",
        project_name="newt-acme-dev",
        services=("newt-acme-dev",),
        present=True,
        pull=True,
    )
    down_command = _build_compose_project_command(
        compose_path="/etc/newt/docker-compose.yml",
        project_name="newt-acme-dev",
        present=False,
        pull=False,
    )

    assert "up -d --remove-orphans newt-acme-dev" in up_command
    assert "pull newt-acme-dev || true" in up_command
    assert "down --remove-orphans" in down_command


@patch("pyinfra_pangolin_kit.deploy.systemd.service")
@patch("pyinfra_pangolin_kit.deploy.files.put")
@patch("pyinfra_pangolin_kit.deploy.files.directory")
@patch("pyinfra_pangolin_kit.deploy.newt_binary")
def test_ensure_newt_systemd_service_writes_files_and_enables_service(
    mock_newt_binary,
    mock_directory,
    mock_put,
    mock_systemd_service,
):
    config = make_config(newt_mode="systemd", newt_docker_socket=None, newt_networks=[])

    ensure_newt_systemd_service(config)

    put_dests = [call.kwargs["dest"] for call in mock_put.call_args_list]
    assert DEFAULT_NEWT_ENV_PATH in put_dests
    assert DEFAULT_NEWT_CONFIG_PATH in put_dests
    assert "/etc/systemd/system/newt.service" in put_dests
    assert mock_newt_binary.call_args.kwargs["binary_path"] == DEFAULT_NEWT_BINARY_PATH
    assert mock_newt_binary.call_args.kwargs["state_dir"] == DEFAULT_NEWT_BINARY_STATE_DIR
    mock_systemd_service.assert_called_once()


@patch("pyinfra_pangolin_kit.deploy.files.put")
@patch("pyinfra_pangolin_kit.deploy.files.directory")
@patch("pyinfra_pangolin_kit.deploy.server.shell")
def test_ensure_newt_container_service_writes_compose_and_runs_docker(
    mock_shell,
    mock_directory,
    mock_put,
):
    config = make_config()

    ensure_newt_container_service(config)

    put_dests = [call.kwargs["dest"] for call in mock_put.call_args_list]
    assert DEFAULT_NEWT_ENV_PATH in put_dests
    assert DEFAULT_NEWT_CONFIG_PATH in put_dests
    assert DEFAULT_NEWT_COMPOSE_PATH in put_dests
    validation_commands = "\n".join(
        command for call in mock_shell.call_args_list for command in call.kwargs["commands"]
    )
    assert "docker compose version" in validation_commands
    assert DEFAULT_NEWT_COMPOSE_PATH in validation_commands
    assert f"up -d --remove-orphans {config.newt_container_name}" in validation_commands


@patch("pyinfra_pangolin_kit.deploy.ensure_newt_container_service")
@patch("pyinfra_pangolin_kit.deploy.write_blueprint")
@patch("pyinfra_pangolin_kit.deploy.fix_newt_permissions")
def test_ensure_newt_runtime_defaults_to_minimal_blueprint(
    mock_fix_permissions,
    mock_write_blueprint,
    mock_ensure_container_service,
):
    ensure_newt_runtime._inner(
        pangolin_endpoint="https://pangolin.example.com",
        newt_id="site-123",
        newt_secret="super-secret",
        newt_mode="container",
        newt_networks=["acme-dev_default"],
    )

    assert mock_write_blueprint.call_args.kwargs["blueprint_contents"] is None
    assert MINIMAL_BLUEPRINT == "public-resources: {}\nprivate-resources: {}\n"
    mock_ensure_container_service.assert_called_once()


# ---------------------------------------------------------------------------
# host.data resolution
# ---------------------------------------------------------------------------


@patch("pyinfra_pangolin_kit.deploy.host")
def test_build_runtime_config_reads_layout_from_host_data(mock_host) -> None:
    mock_host.data = {
        "pangolin_endpoint": "https://pangolin.example.com",
        "newt_id": "site-123",
        "newt_secret": "super-secret",
        "newt_mode": "systemd",
        "newt_binary_path": "/opt/bin/newt-acme",
        "newt_env_path": "/etc/newt/acme/newt.env",
        "newt_config_path": "/etc/newt/acme/config.json",
        "newt_blueprint_path": "/etc/newt/acme/blueprint.yaml",
        "newt_compose_path": "/etc/newt/acme/docker-compose.yml",
        "newt_container_name": "newt-acme",
        "newt_workdir": "/etc/newt/acme",
        "newt_service_name": "newt-acme",
        "newt_binary_state_dir": "/var/lib/newt/acme",
    }

    config = _build_runtime_config()

    assert config.newt_binary_path == "/opt/bin/newt-acme"
    assert config.newt_env_path == "/etc/newt/acme/newt.env"
    assert config.newt_config_path == "/etc/newt/acme/config.json"
    assert config.newt_blueprint_path == "/etc/newt/acme/blueprint.yaml"
    assert config.newt_compose_path == "/etc/newt/acme/docker-compose.yml"
    assert config.newt_container_name == "newt-acme"
    assert config.newt_workdir == "/etc/newt/acme"
    assert config.newt_service_name == "newt-acme"
    assert config.newt_binary_state_dir == "/var/lib/newt/acme"


@patch("pyinfra_pangolin_kit.deploy.newt_binary")
@patch("pyinfra_pangolin_kit.deploy.host")
def test_install_newt_binary_reads_host_data(mock_host, mock_newt_binary) -> None:
    mock_host.data = {
        "newt_version": "1.11.0",
        "newt_binary_path": "/opt/bin/newt-acme",
        "newt_binary_state_dir": "/var/lib/newt/acme",
    }

    path = install_newt_binary()

    assert path == "/opt/bin/newt-acme"
    assert mock_newt_binary.call_args.kwargs["version"] == "1.11.0"
    assert mock_newt_binary.call_args.kwargs["state_dir"] == "/var/lib/newt/acme"


@patch("pyinfra_pangolin_kit.deploy.ensure_newt_container_service")
@patch("pyinfra_pangolin_kit.deploy.write_blueprint")
@patch("pyinfra_pangolin_kit.deploy.fix_newt_permissions")
@patch("pyinfra_pangolin_kit.deploy.host")
def test_ensure_newt_runtime_reads_layout_from_host_data(
    mock_host,
    mock_fix_permissions,
    mock_write_blueprint,
    mock_ensure_container_service,
) -> None:
    mock_host.data = {
        "pangolin_endpoint": "https://pangolin.example.com",
        "newt_id": "site-123",
        "newt_secret": "super-secret",
        "newt_mode": "container",
        "newt_networks": ["acme_default"],
        "newt_workdir": "/etc/newt/acme",
        "newt_env_path": "/etc/newt/acme/newt.env",
        "newt_config_path": "/etc/newt/acme/config.json",
        "newt_blueprint_path": "/etc/newt/acme/blueprint.yaml",
        "newt_compose_path": "/etc/newt/acme/docker-compose.yml",
        "newt_container_name": "newt-acme",
        "newt_service_name": "newt-acme",
        "newt_binary_state_dir": "/var/lib/newt/acme",
    }

    ensure_newt_runtime._inner()

    config = mock_ensure_container_service.call_args.args[0]
    assert config.newt_workdir == "/etc/newt/acme"
    assert config.newt_env_path == "/etc/newt/acme/newt.env"
    assert config.newt_container_name == "newt-acme"
    assert mock_write_blueprint.call_args.kwargs["dest"] == "/etc/newt/acme/blueprint.yaml"


@patch("pyinfra_pangolin_kit.deploy._remove_newt_runtime")
@patch("pyinfra_pangolin_kit.deploy.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_newt_present_false_resolves_layout_from_host_data(
    mock_client, mock_host, mock_remove_runtime
) -> None:
    mock_host.data = {
        "newt_mode": "systemd",
        "newt_workdir": "/etc/newt/acme",
        "newt_env_path": "/etc/newt/acme/newt.env",
        "newt_config_path": "/etc/newt/acme/config.json",
        "newt_blueprint_path": "/etc/newt/acme/blueprint.yaml",
        "newt_compose_path": "/etc/newt/acme/docker-compose.yml",
        "newt_container_name": "newt-acme",
        "newt_service_name": "newt-acme",
        "newt_binary_path": "/opt/bin/newt-acme",
        "newt_binary_state_dir": "/var/lib/newt/acme",
    }
    mock_client.return_value.__enter__.return_value.get_site_by_name.return_value = None

    pangolin_newt._inner(
        pangolin_endpoint="https://pangolin.example.com",
        pangolin_api_url="https://api.pangolin.example.com/v1",
        pangolin_api_key="pk_test",  # pragma: allowlist secret
        org_id="acme",
        site_name="acme-dev",
        present=False,
    )

    kwargs = mock_remove_runtime.call_args.kwargs
    assert kwargs["newt_mode"] == "systemd"
    assert kwargs["newt_workdir"] == "/etc/newt/acme"
    assert kwargs["newt_env_path"] == "/etc/newt/acme/newt.env"
    assert kwargs["newt_config_path"] == "/etc/newt/acme/config.json"
    assert kwargs["newt_service_name"] == "newt-acme"
    assert kwargs["newt_binary_path"] == "/opt/bin/newt-acme"
    assert kwargs["newt_binary_state_dir"] == "/var/lib/newt/acme"


@patch("pyinfra_pangolin_kit.deploy.ensure_newt_runtime")
@patch("pyinfra_pangolin_kit.deploy.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_newt_recovers_the_secret_from_host_data_config_path(
    mock_client, mock_host, mock_ensure_runtime
) -> None:
    from pyinfra.facts.files import File, FileContents

    site = MagicMock()
    site.site_id = 1
    site.newt_id = "nid-42"
    site.secret = None
    client = mock_client.return_value.__enter__.return_value
    client.get_site_by_name.return_value = site
    client.get_site.return_value = site
    mock_host.data = {"newt_config_path": "/etc/newt/acme/config.json"}

    def _fact(fact, **kwargs):
        if fact is File:
            return {"mode": 0o600}
        if fact is FileContents:
            return ['{"endpoint": "wss://p", "id": "nid-42", "secret": "from-file"}']  # pragma: allowlist secret
        return None

    mock_host.get_fact.side_effect = _fact

    pangolin_newt._inner(
        pangolin_endpoint="https://pangolin.example.com",
        pangolin_api_url="https://api.pangolin.example.com/v1",
        pangolin_api_key="pk_test",  # pragma: allowlist secret
        org_id="acme",
        site_name="acme-dev",
        newt_mode="systemd",
    )

    assert mock_host.get_fact.call_args_list[0].kwargs["path"] == "/etc/newt/acme/config.json"
    secret = mock_ensure_runtime.call_args.kwargs["newt_secret"]
    assert isinstance(secret, HiddenValue)
    assert secret.unmask() == "from-file"
