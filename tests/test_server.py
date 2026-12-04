"""
Unit tests for server.py, versions.py and the rendered templates.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from pyinfra_pangolin_kit.facts import PangolinBadgerVersion, PangolinComposeVersions
from pyinfra_pangolin_kit.server import (
    _CROWDSEC_KEY_PLACEHOLDER,
    _backup_cmd,
    _health_check_cmd,
    _sed_badger_version,
    render_compose,
    render_config_files,
)
from pyinfra_pangolin_kit.versions import (
    Version,
    _is_stable,
    compute_upgrade_path,
    fetch_github_release_versions,
    resolve_available_versions,
)

# ---------------------------------------------------------------------------
# Version comparison
# ---------------------------------------------------------------------------


def test_version_ordering_basic():
    assert Version("1.8.0") < Version("1.9.0")
    assert Version("1.9.0") < Version("1.10.0")
    assert Version("1.10.0") < Version("1.17.0")
    assert Version("1.17.0") == Version("1.17.0")
    assert not (Version("1.17.0") < Version("1.8.0"))


def test_version_ordering_v_prefix():
    assert Version("v3.2.0") < Version("v3.4.0")
    assert Version("v3.4.0") == Version("3.4.0")
    assert Version("v1.0.0") == Version("1.0.0")


def test_version_sorting():
    versions = [Version("1.10.0"), Version("1.9.0"), Version("1.8.0"), Version("1.17.0")]
    assert sorted(versions) == [
        Version("1.8.0"),
        Version("1.9.0"),
        Version("1.10.0"),
        Version("1.17.0"),
    ]


def test_version_str_preserves_original():
    assert str(Version("v3.4.0")) == "v3.4.0"
    assert str(Version("1.17.0")) == "1.17.0"


# ---------------------------------------------------------------------------
# Strict release tags
# ---------------------------------------------------------------------------


def test_only_plain_release_tags_are_stable():
    assert _is_stable("1.26.0")
    assert _is_stable("v3.7.16")
    assert not _is_stable("latest")
    assert not _is_stable("1.26")
    assert not _is_stable("1")
    assert not _is_stable("ee-1.26.0")
    assert not _is_stable("postgresql-1.26.0")
    assert not _is_stable("1-amd64")
    assert not _is_stable("v1.8.2-debian")
    assert not _is_stable("3-windowsservercore-ltsc2025")


# ---------------------------------------------------------------------------
# compute_upgrade_path
# ---------------------------------------------------------------------------


def _make_range(start_minor: int, end_minor: int, patch: int = 0, prefix: str = "") -> list[str]:
    return [f"{prefix}1.{m}.{patch}" for m in range(start_minor, end_minor + 1)]


def test_compute_upgrade_path_basic():
    available = _make_range(8, 17)
    path = compute_upgrade_path("1.8.0", available)
    assert path == [f"1.{m}.0" for m in range(9, 18)]


def test_compute_upgrade_path_already_latest():
    available = _make_range(8, 17)
    assert compute_upgrade_path("1.17.0", available) == []


def test_compute_upgrade_path_picks_latest_patch():
    available = ["1.9.0", "1.9.1", "1.9.2", "1.10.0", "1.10.1"]
    assert compute_upgrade_path("1.8.0", available) == ["1.9.2", "1.10.1"]


def test_compute_upgrade_path_v_prefix():
    available = ["v3.2.0", "v3.3.0", "v3.4.0"]
    assert compute_upgrade_path("v3.2.0", available) == ["v3.3.0", "v3.4.0"]


def test_compute_upgrade_path_skips_prerelease():
    available = ["1.9.0", "1.10.0-rc.1", "1.10.0", "1.11.0-beta"]
    assert compute_upgrade_path("1.8.0", available) == ["1.9.0", "1.10.0"]


def test_compute_upgrade_path_single_target():
    assert compute_upgrade_path("1.8.0", ["1.17.0"]) == ["1.17.0"]


# ---------------------------------------------------------------------------
# Facts – process()
# ---------------------------------------------------------------------------


def test_pangolin_compose_versions_fact_process():
    fact = PangolinComposeVersions()
    output = ['{"pangolin": "1.8.0", "gerbil": "1.1.0", "traefik": "v3.2.0"}']
    assert fact.process(output) == {"pangolin": "1.8.0", "gerbil": "1.1.0", "traefik": "v3.2.0"}


def test_pangolin_compose_versions_fact_process_empty():
    fact = PangolinComposeVersions()
    assert fact.process([]) == {}
    assert fact.process([""]) == {}


def test_pangolin_badger_version_fact_process():
    fact = PangolinBadgerVersion()
    assert fact.process(["v1.2.0"]) == "v1.2.0"
    assert fact.process([""]) is None
    assert fact.process([]) is None


# ---------------------------------------------------------------------------
# resolve_available_versions – routing
# ---------------------------------------------------------------------------


def test_resolve_available_versions_uses_github_for_badger():
    with patch("pyinfra_pangolin_kit.versions.fetch_github_release_versions") as mock_gh:
        mock_gh.return_value = ["v1.0.0", "v1.1.0", "v1.2.0"]
        result = resolve_available_versions("badger")
    mock_gh.assert_called_once_with("fosrl/badger", timeout=10.0)
    assert result == ["v1.0.0", "v1.1.0", "v1.2.0"]


def test_resolve_available_versions_uses_docker_hub_for_pangolin():
    with patch("pyinfra_pangolin_kit.versions.fetch_docker_hub_versions") as mock_dh:
        mock_dh.return_value = ["1.8.0", "1.9.0"]
        result = resolve_available_versions("pangolin")
    mock_dh.assert_called_once_with("fosrl/pangolin", timeout=10.0)
    assert result == ["1.8.0", "1.9.0"]


def test_resolve_available_versions_unknown_service_returns_empty():
    assert resolve_available_versions("unknownservice") == []


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------


def test_compose_renders_pinned_images_and_ports():
    result = render_compose(
        pangolin_version="1.26.0",
        gerbil_version="1.6.0",
        traefik_version="v3.7.16",
    )
    assert "docker.io/fosrl/pangolin:1.26.0" in result
    assert "docker.io/fosrl/gerbil:1.6.0" in result
    assert "docker.io/traefik:v3.7.16" in result
    assert "network_mode: service:gerbil" in result
    assert "51820:51820/udp" in result
    assert "21820:21820/udp" in result
    assert "name: pangolin" in result
    assert "crowdsec:" not in result


def test_compose_renders_crowdsec_when_enabled():
    result = render_compose(
        pangolin_version="1.26.0",
        gerbil_version="1.6.0",
        traefik_version="v3.7.16",
        crowdsec=True,
        crowdsec_version="1.8.2",
    )
    assert "docker.io/crowdsecurity/crowdsec:1.8.2" in result
    assert "crowdsecurity/appsec-virtual-patching" in result
    assert "condition: service_healthy" in result


def test_config_files_render_domains_and_secret():
    files = render_config_files(
        base_domain="example.com",
        dashboard_domain="pangolin.example.com",
        letsencrypt_email="ops@example.com",
        server_secret="s3cr3t",  # pragma: allowlist secret
        badger_version="v1.8.0",
    )
    config = files["config/config.yml"]
    traefik = files["config/traefik/traefik_config.yml"]
    dynamic = files["config/traefik/dynamic_config.yml"]

    assert 'base_domain: "example.com"' in config
    assert 'dashboard_url: "https://pangolin.example.com"' in config
    assert 'secret: "s3cr3t"' in config  # pragma: allowlist secret

    assert "http://pangolin:3001/api/v1/traefik-config" in traefik
    assert 'version: "v1.8.0"' in traefik
    assert 'email: "ops@example.com"' in traefik
    assert "crowdsec-bouncer-traefik-plugin" not in traefik
    assert "- crowdsec@file" not in traefik

    assert "Host(`pangolin.example.com`)" in dynamic
    assert "http://pangolin:3002" in dynamic
    assert "http://pangolin:3000" in dynamic
    assert "crowdsecLapiKey" not in dynamic


def test_config_files_render_crowdsec_blocks_and_files():
    files = render_config_files(
        base_domain="example.com",
        dashboard_domain="pangolin.example.com",
        letsencrypt_email="ops@example.com",
        server_secret="s3cr3t",  # pragma: allowlist secret
        badger_version="v1.8.0",
        crowdsec=True,
    )
    traefik = files["config/traefik/traefik_config.yml"]
    dynamic = files["config/traefik/dynamic_config.yml"]

    assert "github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin" in traefik
    assert "/var/log/traefik/access.log" in traefik
    assert "- crowdsec@file" in traefik
    assert _CROWDSEC_KEY_PLACEHOLDER in dynamic
    assert "crowdsecAppsecHost: crowdsec:7422" in dynamic
    assert "config/crowdsec/profiles.yaml" in files
    assert "config/crowdsec/acquis.d/traefik.yaml" in files
    assert "config/crowdsec/acquis.d/appsec.yaml" in files


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def test_sed_badger_version_handles_quoted_and_plain_values():
    command = _sed_badger_version("/opt/pangolin/config/traefik/traefik_config.yml", "v1.9.0")
    assert "sed -i -E" in command
    assert "v1.9.0" in command
    assert "traefik_config.yml" in command


def test_backup_cmd_includes_compose_and_config():
    command = _backup_cmd("/opt/pangolin", "/srv/backups")
    assert "tar -czf" in command
    assert "docker-compose.yml config" in command
    assert "/srv/backups" in command


# ---------------------------------------------------------------------------
# pangolin_stack – initial install
# ---------------------------------------------------------------------------


def _run_stack(**kwargs):
    from pyinfra_pangolin_kit.server import pangolin_stack

    return [str(c) for c in pangolin_stack._inner(**kwargs)]


@patch("pyinfra_pangolin_kit.server.files")
@patch("pyinfra_pangolin_kit.server.host")
def test_pangolin_stack_initial_install(mock_host, mock_files):
    mock_host.get_fact.return_value = {}  # no compose yet
    mock_host.data.get.return_value = None
    mock_files.directory._inner.return_value = iter([])
    mock_files.put._inner.return_value = iter([])

    commands = _run_stack(
        project_dir="/opt/pangolin",
        base_domain="example.com",
        dashboard_domain="pangolin.example.com",
        letsencrypt_email="ops@example.com",
        server_secret="s3cr3t",  # pragma: allowlist secret
        pangolin_version="1.26.0",
        gerbil_version="1.6.0",
        traefik_version="v3.7.16",
        badger_version="v1.8.0",
    )

    assert any("pull" in c for c in commands)
    assert any("up -d" in c for c in commands)
    assert any("Health check" in c for c in commands)

    # The four managed files were uploaded.
    destinations = [call.kwargs["dest"] for call in mock_files.put._inner.call_args_list]
    assert "/opt/pangolin/docker-compose.yml" in destinations
    assert "/opt/pangolin/config/config.yml" in destinations
    assert "/opt/pangolin/config/traefik/traefik_config.yml" in destinations
    assert "/opt/pangolin/config/traefik/dynamic_config.yml" in destinations

    config_call = next(
        call
        for call in mock_files.put._inner.call_args_list
        if call.kwargs["dest"] == "/opt/pangolin/config/config.yml"
    )
    rendered = config_call.kwargs["src"].getvalue()
    assert "example.com" in rendered
    assert "s3cr3t" in rendered  # pragma: allowlist secret


@patch("pyinfra_pangolin_kit.server.files")
@patch("pyinfra_pangolin_kit.server.host")
def test_pangolin_stack_requires_install_settings(mock_host, mock_files):
    from pyinfra.api import OperationError

    mock_host.get_fact.return_value = {}
    mock_host.data.get.return_value = None

    with pytest.raises(OperationError, match="Missing Pangolin install settings"):
        _run_stack(project_dir="/opt/pangolin")


@patch("pyinfra_pangolin_kit.server.files")
@patch("pyinfra_pangolin_kit.server.host")
def test_pangolin_stack_renders_crowdsec(mock_host, mock_files):
    mock_host.get_fact.return_value = {}
    mock_host.data.get.return_value = None
    mock_files.directory._inner.return_value = iter([])
    mock_files.put._inner.return_value = iter([])

    commands = _run_stack(
        project_dir="/opt/pangolin",
        base_domain="example.com",
        dashboard_domain="pangolin.example.com",
        letsencrypt_email="ops@example.com",
        server_secret="s3cr3t",  # pragma: allowlist secret
        crowdsec=True,
        crowdsec_version="1.8.2",
    )

    destinations = [call.kwargs["dest"] for call in mock_files.put._inner.call_args_list]
    assert "/opt/pangolin/config/crowdsec/profiles.yaml" in destinations
    assert "/etc/logrotate.d/pangolin-traefik" in destinations
    # No bouncer key supplied: the key is generated after the stack is healthy.
    assert any("cscli bouncers add" in c for c in commands)


@patch("pyinfra_pangolin_kit.server.resolve_available_versions")
@patch("pyinfra_pangolin_kit.server.files")
@patch("pyinfra_pangolin_kit.server.host")
def test_pangolin_stack_delegates_to_update_when_installed(mock_host, mock_files, mock_resolve):
    mock_host.get_fact.side_effect = lambda cls, **kw: (
        {"pangolin": "1.26.0", "gerbil": "1.6.0", "traefik": "v3.7.16"} if cls is PangolinComposeVersions else None
    )
    mock_host.data.get.return_value = None
    mock_files.put._inner.return_value = iter([])
    mock_resolve.return_value = ["1.26.0"]

    commands = _run_stack(
        project_dir="/opt/pangolin",
        pangolin_version="1.27.0",
        gerbil_version="1.6.0",
        traefik_version="v3.7.16",
        badger_version="v1.8.0",
    )

    assert any("down" in c for c in commands)
    assert any("pull" in c for c in commands)
    assert any("up -d" in c for c in commands)


# ---------------------------------------------------------------------------
# update_pangolin_stack
# ---------------------------------------------------------------------------


def _run_update_inner(project_dir="/opt/pangolin", **kwargs):
    from pyinfra_pangolin_kit.server import update_pangolin_stack

    return [str(c) for c in update_pangolin_stack._inner(project_dir=project_dir, **kwargs)]


@patch("pyinfra_pangolin_kit.server.resolve_available_versions")
@patch("pyinfra_pangolin_kit.server.files")
@patch("pyinfra_pangolin_kit.server.host")
def test_update_single_round(mock_host, mock_files, mock_resolve):
    mock_host.get_fact.side_effect = lambda cls, **kw: (
        {"pangolin": "1.26.0"} if cls is PangolinComposeVersions else None
    )
    mock_host.data.get.return_value = None
    mock_resolve.return_value = ["1.26.0", "1.27.0"]
    mock_files.put._inner.return_value = iter([])

    commands = _run_update_inner(target_versions={"pangolin": "1.27.0"})

    assert any("tar" in c for c in commands)
    assert any("down" in c for c in commands)
    assert any("pull" in c for c in commands)
    assert any("up -d" in c for c in commands)
    assert any("Exited" in c and "date" in c for c in commands)

    compose_call = next(
        call
        for call in mock_files.put._inner.call_args_list
        if call.kwargs["dest"] == "/opt/pangolin/docker-compose.yml"
    )
    assert "docker.io/fosrl/pangolin:1.27.0" in compose_call.kwargs["src"].getvalue()


@patch("pyinfra_pangolin_kit.server.files")
@patch("pyinfra_pangolin_kit.server.host")
def test_update_is_noop_when_already_at_target(mock_host, mock_files):
    mock_host.get_fact.side_effect = lambda cls, **kw: (
        {"pangolin": "1.27.0"} if cls is PangolinComposeVersions else "v1.8.0"
    )
    mock_host.data.get.return_value = None

    assert _run_update_inner(target_versions={"pangolin": "1.27.0", "badger": "v1.8.0"}) == []
    mock_host.noop.assert_called_once()


@patch("pyinfra_pangolin_kit.server.files")
@patch("pyinfra_pangolin_kit.server.host")
def test_update_refuses_unmanaged_services(mock_host, mock_files):
    from pyinfra.api import OperationError

    mock_host.get_fact.side_effect = lambda cls, **kw: (
        {"pangolin": "1.26.0", "postgres": "18"} if cls is PangolinComposeVersions else None
    )

    with pytest.raises(OperationError, match="does not manage"):
        _run_update_inner(target_versions={"pangolin": "1.27.0"})


@patch("pyinfra_pangolin_kit.server.resolve_available_versions")
@patch("pyinfra_pangolin_kit.server.files")
@patch("pyinfra_pangolin_kit.server.host")
def test_update_badger_is_sed(mock_host, mock_files, mock_resolve):
    mock_host.get_fact.side_effect = lambda cls, **kw: (
        {"pangolin": "1.27.0"} if cls is PangolinComposeVersions else "v1.2.0"
    )
    mock_host.data.get.return_value = None
    mock_resolve.return_value = ["v1.2.0", "v1.3.0"]
    mock_files.put._inner.return_value = iter([])

    commands = _run_update_inner(target_versions={"badger": "v1.3.0"})

    assert any("traefik_config.yml" in c and "v1.3.0" in c for c in commands)


@patch("pyinfra_pangolin_kit.server.resolve_available_versions")
@patch("pyinfra_pangolin_kit.server.files")
@patch("pyinfra_pangolin_kit.server.host")
def test_update_multi_round(mock_host, mock_files, mock_resolve):
    mock_host.get_fact.side_effect = lambda cls, **kw: (
        {"pangolin": "1.24.0"} if cls is PangolinComposeVersions else None
    )
    mock_host.data.get.return_value = None
    mock_resolve.return_value = ["1.24.0", "1.25.0", "1.26.0", "1.27.0"]
    mock_files.put._inner.return_value = iter([])

    commands = _run_update_inner(target_versions={"pangolin": "1.27.0"})

    down_count = sum(1 for c in commands if "down" in c and "docker" in c)
    assert down_count == 3


@patch("pyinfra_pangolin_kit.server.resolve_available_versions")
@patch("pyinfra_pangolin_kit.server.files")
@patch("pyinfra_pangolin_kit.server.host")
def test_update_backup_dir(mock_host, mock_files, mock_resolve):
    mock_host.get_fact.side_effect = lambda cls, **kw: (
        {"pangolin": "1.26.0"} if cls is PangolinComposeVersions else None
    )
    mock_host.data.get.return_value = None
    mock_resolve.return_value = ["1.26.0", "1.27.0"]
    mock_files.put._inner.return_value = iter([])

    commands = _run_update_inner(target_versions={"pangolin": "1.27.0"}, backup_dir="/srv/backups")

    assert any("/srv/backups" in c for c in commands)


@patch("pyinfra_pangolin_kit.server.resolve_available_versions")
@patch("pyinfra_pangolin_kit.server.files")
@patch("pyinfra_pangolin_kit.server.host")
def test_update_crowdsec_round(mock_host, mock_files, mock_resolve):
    mock_host.get_fact.side_effect = lambda cls, **kw: (
        {"pangolin": "1.27.0", "crowdsec": "1.8.0"} if cls is PangolinComposeVersions else None
    )
    mock_host.data.get.return_value = None
    mock_resolve.side_effect = lambda svc, **kw: [] if svc == "pangolin" else ["1.8.0", "1.8.2"]
    mock_files.put._inner.return_value = iter([])

    _run_update_inner(target_versions={"pangolin": "1.27.0", "crowdsec": "1.8.2"})

    compose_call = next(
        call
        for call in mock_files.put._inner.call_args_list
        if call.kwargs["dest"] == "/opt/pangolin/docker-compose.yml"
    )
    assert "docker.io/crowdsecurity/crowdsec:1.8.2" in compose_call.kwargs["src"].getvalue()


# ---------------------------------------------------------------------------
# The compose fact must survive the first install
# ---------------------------------------------------------------------------


def test_the_compose_fact_answers_empty_when_the_file_is_not_there_yet(tmp_path):
    """
    Pyinfra gathers a fact before it runs any operation, so on a first install the file
    does not exist yet.

    The command has to say "no versions" rather than fail.
    """
    import subprocess

    fact = PangolinComposeVersions()
    result = subprocess.run(
        ["sh", "-c", fact.command(project_dir=str(tmp_path))],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert fact.process([result.stdout]) == {}


def test_the_compose_fact_still_reads_the_file_when_it_is_there(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  pangolin:\n    image: docker.io/fosrl/pangolin:1.26.0\n"
        "  traefik:\n    image: docker.io/traefik:v3.7.16\n"
    )
    fact = PangolinComposeVersions()

    import subprocess

    result = subprocess.run(
        ["sh", "-c", fact.command(project_dir=str(tmp_path))],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert fact.process([result.stdout]) == {"pangolin": "1.26.0", "traefik": "v3.7.16"}


def test_the_compose_fact_keys_by_service_name(tmp_path):
    """
    Service keys and image basenames are not always the same; the upgrade contract uses
    the compose service key.
    """
    (tmp_path / "docker-compose.yml").write_text(
        'services:\n  "app":\n    image: registry.example.com:5000/team/pangolin:1.26.0\n'
        "  edge:\n    image: docker.io/traefik:v3.7.16\n"
    )
    fact = PangolinComposeVersions()

    import subprocess

    result = subprocess.run(
        ["sh", "-c", fact.command(project_dir=str(tmp_path))],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert fact.process([result.stdout]) == {"app": "1.26.0", "edge": "v3.7.16"}


def test_render_compose_requires_a_crowdsec_version():
    with pytest.raises(ValueError, match="crowdsec_version is required"):
        render_compose(
            pangolin_version="1.26.0",
            gerbil_version="1.6.0",
            traefik_version="v3.7.16",
            crowdsec=True,
        )


def test_health_check_detects_stopped_and_unhealthy_containers():
    command = _health_check_cmd("/opt/pangolin")

    assert "ps -a" in command
    assert "unhealthy" in command
    assert "Exited" in command
    assert "Restarting" in command


def test_compute_upgrade_path_stops_at_the_target():
    assert compute_upgrade_path("1.24.0", ["1.24.0", "1.25.0", "1.26.0", "1.27.0"], target="1.26.0") == [
        "1.25.0",
        "1.26.0",
    ]
    # The target may be newer than anything discovery returned.
    assert compute_upgrade_path("1.24.0", ["1.25.0"], target="1.26.0") == [
        "1.25.0",
        "1.26.0",
    ]


def test_compute_upgrade_path_ignores_a_non_stable_target():
    assert compute_upgrade_path("1.24.0", ["1.25.0"], target="latest") == ["1.25.0"]


def test_fetch_github_release_versions_paginates():
    from unittest.mock import MagicMock

    def _response(releases):
        response = MagicMock()
        response.json.return_value = releases
        return response

    first_page = [{"tag_name": f"v1.{index}.0", "prerelease": False, "draft": False} for index in range(100)]
    second_page = [{"tag_name": "v2.0.0", "prerelease": False, "draft": False}]

    with patch("httpx.Client") as mock_client_cls:
        client = mock_client_cls.return_value.__enter__.return_value
        client.get.side_effect = [_response(first_page), _response(second_page)]
        tags = fetch_github_release_versions("fosrl/badger")

    assert "v2.0.0" in tags
    assert client.get.call_count == 2
