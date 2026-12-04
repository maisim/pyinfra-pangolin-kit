"""
Tests for patching an existing Docker Compose file with the Newt service.
"""

from pathlib import Path

import pytest
from pyinfra.api import Config, FileUploadCommand, Inventory, OperationError, State
from pyinfra.api.connect import connect_all
from pyinfra.context import ctx_host, ctx_state

from pyinfra_pangolin_kit import compose_newt, render_newt_service_yaml
from pyinfra_pangolin_kit.compose import dump_compose, load_compose, load_service, merge_newt
from pyinfra_pangolin_kit.deploy import _build_runtime_config
from pyinfra_pangolin_kit.newt import render_newt_env

PATH = "/srv/immich/docker-compose.yml"

APP_COMPOSE = """\
# The immich stack, maintained by hand.
services:
  immich-server:
    image: ghcr.io/immich-app/immich-server:release  # pinned
  postgres:
    image: postgres:14
"""


def _config(**overrides):
    base = {
        "pangolin_endpoint": "wss://pangolin.example.com/tunnel",
        "newt_id": "site-123",
        "newt_secret": "super-secret",  # pragma: allowlist secret
        "newt_mode": "container",
        "newt_networks": ["acme_default"],
    }
    base.update(overrides)
    return _build_runtime_config(**base)


def _merge(compose, *, target_network=None, target_services=(), extra_networks=(), config=None):
    config = config or _config()
    service = load_service(render_newt_service_yaml(config), PATH)
    merge_newt(
        compose,
        service,
        newt_name=config.newt_container_name,
        target_network=target_network,
        target_services=target_services,
        extra_networks=extra_networks,
        path=PATH,
    )
    return compose


def test_the_operation_and_its_renderer_are_exported() -> None:
    """
    The package re-exports both names; `import pyinfra_pangolin_kit` must see them.
    """
    assert callable(compose_newt)
    assert callable(render_newt_service_yaml)


@pytest.mark.parametrize("text", ["", "42\n", "- just\n- a list\n"])
def test_load_compose_rejects_empty_or_non_mapping_files(text) -> None:
    with pytest.raises(OperationError):
        load_compose(text, PATH)


def test_merge_adds_the_newt_service_and_preserves_the_others() -> None:
    compose = _merge(load_compose(APP_COMPOSE, PATH))

    assert set(compose["services"]) == {"immich-server", "postgres", "newt"}
    assert compose["services"]["newt"]["image"].startswith("fosrl/newt:")
    # No network section when neither a target nor an extra network is asked for.
    assert "networks" not in compose


def test_merge_creates_the_target_network_and_attaches_both_sides() -> None:
    compose = _merge(
        load_compose(APP_COMPOSE, PATH),
        target_network="newt-net",
        target_services=("immich-server",),
    )

    assert compose["networks"]["newt-net"] == {}
    assert "newt-net" in compose["services"]["newt"]["networks"]
    assert "newt-net" in compose["services"]["immich-server"]["networks"]


def test_attach_network_handles_the_mapping_syntax() -> None:
    """
    Compose's long syntax (`networks: {front: {aliases: [...]}}`) is a mapping, not a
    list.
    """
    compose_yaml = """\
services:
  immich-server:
    image: ghcr.io/immich-app/immich-server:release
    networks:
      front:
        aliases: [immich]
networks:
  front: {}
"""
    compose = _merge(
        load_compose(compose_yaml, PATH),
        target_network="newt-net",
        target_services=("immich-server",),
    )

    assert compose["services"]["immich-server"]["networks"]["front"] == {"aliases": ["immich"]}
    assert compose["services"]["immich-server"]["networks"]["newt-net"] == {}


def test_attach_network_refuses_network_mode() -> None:
    """
    Compose rejects a service that declares both network_mode and networks.
    """
    compose_yaml = """\
services:
  immich-server:
    image: ghcr.io/immich-app/immich-server:release
    network_mode: host
"""
    compose = load_compose(compose_yaml, PATH)

    with pytest.raises(OperationError, match="network_mode"):
        _merge(compose, target_network="newt-net", target_services=("immich-server",))


def test_merge_refuses_a_missing_target_service() -> None:
    compose = load_compose(APP_COMPOSE, PATH)

    with pytest.raises(OperationError, match="not found"):
        _merge(compose, target_network="newt-net", target_services=("immich-servr",))


def test_merge_declares_external_networks_once_and_is_idempotent() -> None:
    compose = load_compose(APP_COMPOSE, PATH)

    _merge(compose, extra_networks=("proxy",))
    assert compose["networks"]["proxy"] == {"external": True, "name": "proxy"}

    _merge(compose, extra_networks=("proxy",))
    assert compose["networks"]["proxy"] == {"external": True, "name": "proxy"}


def test_merge_preserves_comments_and_key_order() -> None:
    compose = _merge(load_compose(APP_COMPOSE, PATH))

    rendered = dump_compose(compose)

    assert "# The immich stack, maintained by hand." in rendered
    assert "# pinned" in rendered
    assert rendered.index("immich-server") < rendered.index("postgres") < rendered.index("newt")


def test_the_newt_service_carries_volumes_and_healthcheck() -> None:
    service = load_service(
        render_newt_service_yaml(_config(newt_health_file="/tmp/newt.healthy")),
        PATH,
    )["newt"]

    assert service["env_file"] == "/etc/newt/newt.env"
    assert "/etc/newt/config.json:/etc/newt/config.json:ro" in service["volumes"]
    assert service["healthcheck"]["test"] == ["CMD-SHELL", "test -f /tmp/newt.healthy"]


def test_render_newt_env_has_no_blank_lines() -> None:
    """
    Optional variables are omitted, not replaced by empty lines.
    """
    rendered = render_newt_env(_config())

    assert "\n\n" not in rendered
    assert rendered.startswith("BLUEPRINT_FILE=")
    assert rendered.endswith("\n")


def _uploaded_text(command: FileUploadCommand) -> str:
    if isinstance(command.src, str):
        return command.src
    command.src.seek(0)
    return command.src.read()


def test_the_operation_emits_commands_without_touching_the_file(tmp_path: Path) -> None:
    """
    Drive ``compose_newt`` through pyinfra's operation wrapper.

    The body must only use ``_inner`` generators: calling a decorated operation there
    raises "Operation called within another operation". Preparing the deploy must leave
    the compose file on disk untouched.
    """
    compose = tmp_path / "docker-compose.yml"
    compose.write_text(APP_COMPOSE)
    inventory = Inventory(([("@local", {})], {}), override_data={})
    state = State(inventory, Config())
    connect_all(state)
    host = inventory.get_host("@local")

    with ctx_state.use(state), ctx_host.use(host):
        meta = compose_newt(
            compose_path=str(compose),
            pangolin_endpoint="wss://pangolin.example.com/tunnel",
            newt_id="site-123",
            newt_secret="super-secret",  # pragma: allowlist secret
            newt_workdir=str(tmp_path / "newt"),
            newt_target_network="newt-net",
            newt_target_services=["immich-server"],
        )
        commands = list(state.get_op_data_for_host(host, meta._hash).command_generator())

    uploads = {command.dest: _uploaded_text(command) for command in commands if isinstance(command, FileUploadCommand)}
    rendered = uploads[str(compose)]
    assert "# The immich stack, maintained by hand." in rendered
    assert "newt:" in rendered
    assert "newt-net" in rendered
    assert compose.read_text() == APP_COMPOSE


def test_compose_newt_normalizes_a_bare_docker_socket(tmp_path: Path) -> None:
    """
    A bare socket path becomes unix://, which is what the renderer turns into a mount.
    """
    compose = tmp_path / "docker-compose.yml"
    compose.write_text(APP_COMPOSE)
    inventory = Inventory(([("@local", {})], {}), override_data={})
    state = State(inventory, Config())
    connect_all(state)
    host = inventory.get_host("@local")

    with ctx_state.use(state), ctx_host.use(host):
        meta = compose_newt(
            compose_path=str(compose),
            pangolin_endpoint="wss://pangolin.example.com/tunnel",
            newt_id="site-123",
            newt_secret="super-secret",  # pragma: allowlist secret
            newt_workdir=str(tmp_path / "newt"),
            newt_docker_socket="/var/run/docker.sock",
        )
        commands = list(state.get_op_data_for_host(host, meta._hash).command_generator())

    uploads = {command.dest: _uploaded_text(command) for command in commands if isinstance(command, FileUploadCommand)}
    env = uploads[str(tmp_path / "newt" / "newt.env")]
    rendered_compose = uploads[str(compose)]

    assert "DOCKER_SOCKET=unix:///var/run/docker.sock" in env
    assert "/var/run/docker.sock:/var/run/docker.sock:ro" in rendered_compose


def test_compose_newt_does_not_mount_a_tcp_socket(tmp_path: Path) -> None:
    compose = tmp_path / "docker-compose.yml"
    compose.write_text(APP_COMPOSE)
    inventory = Inventory(([("@local", {})], {}), override_data={})
    state = State(inventory, Config())
    connect_all(state)
    host = inventory.get_host("@local")

    with ctx_state.use(state), ctx_host.use(host):
        meta = compose_newt(
            compose_path=str(compose),
            pangolin_endpoint="wss://pangolin.example.com/tunnel",
            newt_id="site-123",
            newt_secret="super-secret",  # pragma: allowlist secret
            newt_workdir=str(tmp_path / "newt"),
            newt_docker_socket="tcp://docker-proxy.internal:2375",
        )
        commands = list(state.get_op_data_for_host(host, meta._hash).command_generator())

    uploads = {command.dest: _uploaded_text(command) for command in commands if isinstance(command, FileUploadCommand)}
    env = uploads[str(tmp_path / "newt" / "newt.env")]
    rendered_compose = uploads[str(compose)]

    assert "DOCKER_SOCKET=tcp://docker-proxy.internal:2375" in env
    assert "docker-proxy.internal" not in rendered_compose
