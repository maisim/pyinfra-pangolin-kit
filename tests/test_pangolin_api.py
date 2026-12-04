"""
Tests for Pangolin API operations and the pangolin_newt deploy.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from pyinfra.api import FunctionCommand, HiddenValue, OperationError

from pyinfra_pangolin_kit.deploy import pangolin_newt
from pyinfra_pangolin_kit.operations import (
    _pangolin_apply_blueprint,
    _pangolin_create_domain,
    _pangolin_create_resource,
    _pangolin_create_site,
    _pangolin_create_target,
    _pangolin_delete_domain,
    _pangolin_delete_resource,
    _pangolin_delete_site,
    _pangolin_delete_target,
    _pangolin_ensure_http_resource,
    pangolin_blueprint,
    pangolin_domain,
    pangolin_http_resource,
    pangolin_resource,
    pangolin_site,
    pangolin_target,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

API_URL = "https://api.pangolin.example.com/v1"
API_KEY = "pk_test"
ORG_ID = "acme"


def _make_site(site_id=1, nice_id="acme-dev", newt_id="nid-42", secret="s3cr3t"):
    s = MagicMock()
    s.site_id = site_id
    s.nice_id = nice_id
    s.newt_id = newt_id
    s.secret = secret
    return s


def _make_resource(
    resource_id=7,
    nice_id="acme-odoo",
    subdomain="*",
    name="Acme Odoo",
    full_domain=None,
):
    r = MagicMock()
    r.resource_id = resource_id
    r.nice_id = nice_id
    r.name = name
    r.full_domain = full_domain
    # A real value, not the MagicMock attribute a bare instance would hand out: the composite
    # operation compares it against what the caller asked for.
    r.subdomain = subdomain
    return r


def _make_target(target_id=99, site_id=1, ip="odoo", port=8069):
    t = MagicMock()
    t.target_id = target_id
    t.site_id = site_id
    t.ip = ip
    t.port = port
    return t


# ---------------------------------------------------------------------------
# Helper function unit tests
# ---------------------------------------------------------------------------


@patch("pangolin_client.PangolinClient")
def test_pangolin_create_site_calls_ensure_site(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value

    _pangolin_create_site(API_URL, API_KEY, ORG_ID, "Acme Dev", "acme-dev")

    mock_client.assert_called_once_with(base_url=API_URL, api_key=API_KEY)
    client_instance.ensure_site.assert_called_once_with(ORG_ID, name="Acme Dev", nice_id="acme-dev")


@patch("pangolin_client.PangolinClient")
def test_pangolin_delete_site_calls_delete_site(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value

    _pangolin_delete_site(API_URL, API_KEY, 42)

    client_instance.delete_site.assert_called_once_with(42)


@patch("pangolin_client.PangolinClient")
def test_pangolin_create_resource_passes_correct_args(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value

    _pangolin_create_resource(API_URL, API_KEY, ORG_ID, "Acme Odoo", "dom-1", "acme-dev")

    client_instance.create_resource.assert_called_once()
    _, call_args = client_instance.create_resource.call_args
    # first positional arg is org_id; second is CreateResourceRequest
    assert client_instance.create_resource.call_args.args[0] == ORG_ID
    req = client_instance.create_resource.call_args.args[1]
    assert req.name == "Acme Odoo"
    assert req.domain_id == "dom-1"
    assert req.subdomain == "acme-dev"


@patch("pangolin_client.PangolinClient")
def test_pangolin_delete_resource_calls_delete_resource(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value

    _pangolin_delete_resource(API_URL, API_KEY, 7)

    client_instance.delete_resource.assert_called_once_with(7)


@patch("pangolin_client.PangolinClient")
def test_pangolin_create_target_passes_correct_args(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value

    _pangolin_create_target(API_URL, API_KEY, 7, 1, "odoo", 8069, "http")

    client_instance.create_target.assert_called_once()
    assert client_instance.create_target.call_args.args[0] == 7
    req = client_instance.create_target.call_args.args[1]
    assert req.site_id == 1
    assert req.ip == "odoo"
    assert req.port == 8069
    assert req.method == "http"


@patch("pangolin_client.PangolinClient")
def test_pangolin_delete_target_calls_delete_target(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value

    _pangolin_delete_target(API_URL, API_KEY, 99)

    client_instance.delete_target.assert_called_once_with(99)


# ---------------------------------------------------------------------------
# pangolin_site operation
# ---------------------------------------------------------------------------


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_site_noops_when_site_already_exists(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_site_by_name.return_value = _make_site()

    commands = list(pangolin_site._inner(API_URL, API_KEY, ORG_ID, "acme-dev"))

    assert commands == []
    mock_host.noop.assert_called_once()


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_site_yields_create_command_when_absent(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_site_by_name.return_value = None

    commands = list(pangolin_site._inner(API_URL, API_KEY, ORG_ID, "acme-dev"))

    assert len(commands) == 1
    cmd = commands[0]
    assert isinstance(cmd, FunctionCommand)
    assert cmd.function is _pangolin_create_site
    assert cmd.args[2] == ORG_ID
    assert cmd.args[3] == "acme-dev"
    assert cmd.args[4] == "acme-dev"  # nice_id defaults to name


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_site_uses_explicit_nice_id(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_site_by_name.return_value = None

    commands = list(pangolin_site._inner(API_URL, API_KEY, ORG_ID, "Acme Dev", nice_id="acme-dev"))

    assert commands[0].args[3] == "Acme Dev"
    assert commands[0].args[4] == "acme-dev"
    client_instance.get_site_by_name.assert_called_once_with(ORG_ID, "Acme Dev")


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_site_yields_delete_command_when_present_false(mock_client, mock_host):
    mock_host.noop = MagicMock()
    site = _make_site(site_id=42)
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_site_by_name.return_value = site

    commands = list(pangolin_site._inner(API_URL, API_KEY, ORG_ID, "acme-dev", present=False))

    assert len(commands) == 1
    cmd = commands[0]
    assert isinstance(cmd, FunctionCommand)
    assert cmd.function is _pangolin_delete_site
    assert cmd.args[2] == 42


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_site_noops_delete_when_already_absent(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_site_by_name.return_value = None

    commands = list(pangolin_site._inner(API_URL, API_KEY, ORG_ID, "acme-dev", present=False))

    assert commands == []
    mock_host.noop.assert_called_once()


# ---------------------------------------------------------------------------
# pangolin_resource operation
# ---------------------------------------------------------------------------


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_resource_noops_when_already_exists(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_resource_by_nice_id.return_value = _make_resource()

    commands = list(pangolin_resource._inner(API_URL, API_KEY, ORG_ID, "Acme Odoo", "dom-1", nice_id="acme-odoo"))

    assert commands == []
    mock_host.noop.assert_called_once()


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_resource_yields_create_command_when_absent(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_resource_by_nice_id.return_value = None

    commands = list(
        pangolin_resource._inner(API_URL, API_KEY, ORG_ID, "Acme Odoo", "dom-1", nice_id="acme-odoo", subdomain="acme")
    )

    assert len(commands) == 1
    cmd = commands[0]
    assert isinstance(cmd, FunctionCommand)
    assert cmd.function is _pangolin_create_resource
    assert cmd.args[2] == ORG_ID
    assert cmd.args[3] == "Acme Odoo"
    assert cmd.args[4] == "dom-1"
    assert cmd.args[5] == "acme"  # subdomain


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_resource_yields_delete_command_when_present_false(mock_client, mock_host):
    mock_host.noop = MagicMock()
    resource = _make_resource(resource_id=7)
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_resource_by_nice_id.return_value = resource

    commands = list(pangolin_resource._inner(API_URL, API_KEY, ORG_ID, "Acme Odoo", "dom-1", present=False))

    assert len(commands) == 1
    assert commands[0].function is _pangolin_delete_resource
    assert commands[0].args[2] == 7


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_resource_finds_by_full_domain_when_niceid_misses(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_resource_by_nice_id.return_value = None
    client_instance.list_domains.return_value = [_make_domain(base_domain="example.com")]
    client_instance.list_resources.return_value = [
        _make_resource(nice_id="generated", subdomain="acme", full_domain="acme.example.com")
    ]

    commands = list(
        pangolin_resource._inner(API_URL, API_KEY, ORG_ID, "Acme Odoo", "dom-1", subdomain="acme", present=False)
    )

    assert len(commands) == 1
    assert commands[0].function is _pangolin_delete_resource
    assert commands[0].args[2] == 7


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_resource_paginates_the_lookup(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_resource_by_nice_id.return_value = None
    client_instance.list_domains.return_value = [_make_domain(base_domain="example.com")]
    first_page = [MagicMock() for _ in range(100)]
    second_page = [_make_resource(resource_id=42, subdomain="acme", full_domain="acme.example.com")]
    client_instance.list_resources.side_effect = [first_page, second_page]

    commands = list(
        pangolin_resource._inner(API_URL, API_KEY, ORG_ID, "Acme Odoo", "dom-1", subdomain="acme", present=False)
    )

    assert commands[0].args[2] == 42
    assert client_instance.list_resources.call_args_list[1].kwargs["page"] == 2


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_resource_refuses_duplicate_full_domains(mock_client, mock_host):
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_resource_by_nice_id.return_value = None
    client_instance.list_domains.return_value = [_make_domain(base_domain="example.com")]
    client_instance.list_resources.return_value = [
        _make_resource(resource_id=1, subdomain="acme", full_domain="acme.example.com"),
        _make_resource(resource_id=2, subdomain="acme", full_domain="acme.example.com"),
    ]

    with pytest.raises(OperationError, match="share the full domain"):
        list(pangolin_resource._inner(API_URL, API_KEY, ORG_ID, "Acme Odoo", "dom-1", subdomain="acme", present=False))


@patch("pangolin_client.PangolinClient")
def test_the_http_resource_removal_finds_the_full_domain_match(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value
    domain = _make_domain(base_domain="example.com")
    site = _make_site()
    client_instance.get_domain_by_base.return_value = domain
    client_instance.get_site_by_name.return_value = site
    client_instance.get_resource_by_nice_id.return_value = None
    client_instance.list_resources.return_value = [
        _make_resource(resource_id=7, subdomain="acme", full_domain="acme.example.com")
    ]
    client_instance.list_targets.return_value = []

    _pangolin_ensure_http_resource(
        API_URL,
        API_KEY,
        ORG_ID,
        "example.com",
        "acme-dev",
        "Acme Odoo",
        "acme",
        "odoo",
        8069,
        "http",
        False,
    )

    client_instance.delete_resource.assert_called_once_with(7)


# ---------------------------------------------------------------------------
# pangolin_target operation
# ---------------------------------------------------------------------------


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_target_noops_when_target_already_exists(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.list_targets.return_value = [_make_target(site_id=1, ip="odoo", port=8069)]

    commands = list(pangolin_target._inner(API_URL, API_KEY, 7, 1, "odoo", 8069))

    assert commands == []
    mock_host.noop.assert_called_once()


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_target_yields_create_command_when_absent(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.list_targets.return_value = []

    commands = list(pangolin_target._inner(API_URL, API_KEY, 7, 1, "odoo", 8069, method="https"))

    assert len(commands) == 1
    cmd = commands[0]
    assert isinstance(cmd, FunctionCommand)
    assert cmd.function is _pangolin_create_target
    assert cmd.args == [API_URL, API_KEY, 7, 1, "odoo", 8069, "https"]


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_target_matches_by_site_ip_port(mock_client, mock_host):
    """
    A target for a different site on the same resource does not count as existing.
    """
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    # Different site_id
    client_instance.list_targets.return_value = [_make_target(site_id=99, ip="odoo", port=8069)]

    commands = list(pangolin_target._inner(API_URL, API_KEY, 7, 1, "odoo", 8069))

    assert len(commands) == 1
    assert commands[0].function is _pangolin_create_target


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_target_treats_method_as_create_only(mock_client, mock_host):
    """
    The identity is (site_id, ip, port); a different method is not a different target.
    """
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.list_targets.return_value = [_make_target(site_id=1, ip="odoo", port=8069)]

    commands = list(pangolin_target._inner(API_URL, API_KEY, 7, 1, "odoo", 8069, method="https"))

    assert commands == []
    mock_host.noop.assert_called_once()


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_target_yields_delete_command_when_present_false(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.list_targets.return_value = [_make_target(target_id=99, site_id=1, ip="odoo", port=8069)]

    commands = list(pangolin_target._inner(API_URL, API_KEY, 7, 1, "odoo", 8069, present=False))

    assert len(commands) == 1
    assert commands[0].function is _pangolin_delete_target
    assert commands[0].args[2] == 99


# ---------------------------------------------------------------------------
# pangolin_newt deploy
# ---------------------------------------------------------------------------


@patch("pyinfra_pangolin_kit.deploy.ensure_newt_runtime")
@patch("pangolin_client.PangolinClient")
def test_pangolin_newt_uses_existing_site_credentials(mock_client, mock_ensure_runtime):
    site = _make_site(newt_id="nid-42", secret="mysecret")
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_site_by_name.return_value = site

    pangolin_newt._inner(
        pangolin_endpoint="https://pangolin.example.com",
        pangolin_api_url=API_URL,
        pangolin_api_key=API_KEY,
        org_id=ORG_ID,
        site_name="acme-dev",
        newt_networks=["acme_default"],
    )

    client_instance.ensure_site.assert_not_called()
    mock_ensure_runtime.assert_called_once()
    assert mock_ensure_runtime.call_args.kwargs["newt_id"] == "nid-42"
    # Wrapped, so the call's own arguments do not print it; .unmask() is what the files get.
    assert mock_ensure_runtime.call_args.kwargs["newt_secret"].unmask() == "mysecret"


@patch("pyinfra_pangolin_kit.deploy.ensure_newt_runtime")
@patch("pangolin_client.PangolinClient")
def test_pangolin_newt_creates_site_when_absent(mock_client, mock_ensure_runtime):
    new_site = _make_site(newt_id="new-id", secret="new-secret")
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_site_by_name.return_value = None
    client_instance.ensure_site.return_value = (new_site, True)

    pangolin_newt._inner(
        pangolin_endpoint="https://pangolin.example.com",
        pangolin_api_url=API_URL,
        pangolin_api_key=API_KEY,
        org_id=ORG_ID,
        site_name="acme-dev",
        newt_networks=["acme_default"],
    )

    client_instance.ensure_site.assert_called_once_with(ORG_ID, name="acme-dev", nice_id="acme-dev")
    assert mock_ensure_runtime.call_args.kwargs["newt_id"] == "new-id"
    # Wrapped, so the call's own arguments do not print it; .unmask() is what the files get.
    assert mock_ensure_runtime.call_args.kwargs["newt_secret"].unmask() == "new-secret"


@patch("pyinfra_pangolin_kit.deploy.host")
@patch("pyinfra_pangolin_kit.deploy.ensure_newt_runtime")
@patch("pangolin_client.PangolinClient")
def test_pangolin_newt_refuses_to_recreate_a_site_it_cannot_unlock(mock_client, mock_ensure_runtime, mock_host):
    """
    Pangolin returns a site's secret once, at creation, so a site whose secret cannot be
    found is a site whose config was lost.

    Recreating it would orphan every target and resource attached to it, and a read that
    came back empty is not evidence that the site is gone — it used to be answered by
    deleting and recreating it.
    """
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_site_by_name.return_value = _make_site(newt_id="nid-42", secret=None)
    # No config on the host to read the secret from either.
    mock_host.get_fact.return_value = None

    with pytest.raises(OperationError, match="not recoverable"):
        pangolin_newt._inner(
            pangolin_endpoint="https://pangolin.example.com",
            pangolin_api_url=API_URL,
            pangolin_api_key=API_KEY,
            org_id=ORG_ID,
            site_name="acme-dev",
            newt_networks=["acme_default"],
        )

    client_instance.delete_site.assert_not_called()
    client_instance.ensure_site.assert_not_called()
    mock_ensure_runtime.assert_not_called()


@patch("pyinfra_pangolin_kit.deploy._remove_newt_runtime")
@patch("pangolin_client.PangolinClient")
def test_pangolin_newt_removes_runtime_and_deletes_site_when_present_false(mock_client, mock_remove):
    site = _make_site(site_id=42)
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_site_by_name.return_value = site

    pangolin_newt._inner(
        pangolin_endpoint="https://pangolin.example.com",
        pangolin_api_url=API_URL,
        pangolin_api_key=API_KEY,
        org_id=ORG_ID,
        site_name="acme-dev",
        present=False,
        newt_networks=["acme_default"],
    )

    mock_remove.assert_called_once()
    client_instance.delete_site.assert_called_once_with(42)


# ---------------------------------------------------------------------------
# pangolin_http_resource — the composite operation
#
# It exists because the ids the two operations below it need are only knowable once the object
# before them exists: a resource's id is what its target is attached to. Nothing here can be
# asserted by calling the pieces in sequence.
# ---------------------------------------------------------------------------

DOMAIN_ID = "dom-1"
BASE_DOMAIN = "runboat.example.com"
SITE_NAME = "runboat"


def _make_domain(domain_id=DOMAIN_ID, base_domain=BASE_DOMAIN):
    d = MagicMock()
    d.domain_id = domain_id
    d.base_domain = base_domain
    return d


def _ensure(**overrides):
    kwargs = {
        "api_url": API_URL,
        "api_key": API_KEY,
        "org_id": ORG_ID,
        "base_domain": BASE_DOMAIN,
        "site_name": SITE_NAME,
        "resource_name": "runboat-builds",
        "subdomain": "*",
        "ip": "127.0.0.1",
        "port": 80,
        "method": "http",
        "present": True,
    }
    kwargs.update(overrides)
    return _pangolin_ensure_http_resource(**kwargs)


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_http_resource_resolves_the_domain_by_its_own_value(mock_client, mock_host):
    """
    Never through the blueprint endpoint, which picks the wrong parent when two domains
    share a suffix — ``runboat.example.com`` beside ``runboat-dev.example.com``.
    """
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = _make_domain()
    client_instance.get_site_by_name.return_value = _make_site()
    client_instance.get_resource_by_nice_id.return_value = None

    list(
        pangolin_http_resource._inner(
            API_URL,
            API_KEY,
            ORG_ID,
            "runboat-dev.example.com",
            SITE_NAME,
            "runboat-dev-builds",
            subdomain="*",
            ip="127.0.0.1",
            port=80,
        )
    )

    client_instance.get_domain_by_base.assert_called_once_with(ORG_ID, "runboat-dev.example.com")
    assert not client_instance.apply_blueprint.called


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_http_resource_noops_when_everything_is_in_place(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = _make_domain()
    client_instance.get_site_by_name.return_value = _make_site(site_id=1)
    client_instance.get_resource_by_nice_id.return_value = _make_resource(resource_id=7)
    client_instance.list_targets.return_value = [_make_target(site_id=1, ip="127.0.0.1", port=80)]

    commands = list(
        pangolin_http_resource._inner(
            API_URL, API_KEY, ORG_ID, BASE_DOMAIN, SITE_NAME, "runboat-builds", subdomain="*", ip="127.0.0.1", port=80
        )
    )

    assert commands == []
    mock_host.noop.assert_called_once()


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_http_resource_yields_one_command_carrying_the_whole_chain(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = _make_domain()
    client_instance.get_site_by_name.return_value = _make_site()
    client_instance.get_resource_by_nice_id.return_value = None

    commands = list(
        pangolin_http_resource._inner(
            API_URL,
            API_KEY,
            ORG_ID,
            BASE_DOMAIN,
            SITE_NAME,
            "runboat-builds",
            subdomain="*.mail",
            ip="127.0.0.1",
            port=80,
        )
    )

    assert len(commands) == 1
    assert isinstance(commands[0], FunctionCommand)
    assert commands[0].function is _pangolin_ensure_http_resource
    assert commands[0].args[3] == BASE_DOMAIN
    assert commands[0].args[4] == SITE_NAME
    assert commands[0].args[6] == "*.mail"


@pytest.mark.parametrize("subdomain", ["*", "*.mail", None])
@patch("pangolin_client.PangolinClient")
def test_a_wildcard_subdomain_reaches_the_api_unchanged(mock_client, subdomain):
    """
    ``*`` and ``*.label`` are what the server's wildcardSubdomainSchema accepts; rewriting
    either on the way would quietly publish the resource at a name nobody asked for.
    """
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = _make_domain()
    client_instance.get_site_by_name.return_value = _make_site(site_id=1)
    client_instance.get_resource_by_nice_id.return_value = None
    client_instance.create_resource.return_value = _make_resource(resource_id=7)
    client_instance.list_targets.return_value = []

    _ensure(subdomain=subdomain)

    request = client_instance.create_resource.call_args.args[1]
    assert request.subdomain == subdomain
    assert request.domain_id == DOMAIN_ID


@patch("pangolin_client.PangolinClient")
def test_the_target_is_attached_to_the_site_the_name_resolved_to(mock_client):
    """
    The site id is looked up, never assumed: a resource pointed at the wrong site routes
    nowhere.
    """
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = _make_domain()
    client_instance.get_site_by_name.return_value = _make_site(site_id=42)
    client_instance.get_resource_by_nice_id.return_value = None
    client_instance.create_resource.return_value = _make_resource(resource_id=7)
    client_instance.list_targets.return_value = []

    _ensure(ip="10.0.0.5", port=8080, method="http")

    request = client_instance.create_target.call_args.args[1]
    assert request.site_id == 42
    assert (request.ip, request.port) == ("10.0.0.5", 8080)
    assert client_instance.create_target.call_args.args[0] == 7


@patch("pangolin_client.PangolinClient")
def test_an_existing_target_is_not_created_twice(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = _make_domain()
    client_instance.get_site_by_name.return_value = _make_site(site_id=1)
    client_instance.get_resource_by_nice_id.return_value = _make_resource(resource_id=7)
    client_instance.list_targets.return_value = [_make_target(site_id=1, ip="127.0.0.1", port=80)]

    _ensure()

    assert not client_instance.create_resource.called
    assert not client_instance.create_target.called


@patch("pangolin_client.PangolinClient")
def test_a_resource_answering_at_another_hostname_is_refused(mock_client):
    """
    The API cannot move a resource between hostnames, and the hostname is the whole point:

    keeping the old one would leave a deployment that looks applied and answers at the
    wrong address.
    """
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = _make_domain()
    client_instance.get_site_by_name.return_value = _make_site()
    existing = _make_resource(resource_id=7)
    existing.subdomain = "old-name"
    client_instance.get_resource_by_nice_id.return_value = existing

    with pytest.raises(OperationError, match="does not move a resource between hostnames"):
        _ensure(subdomain="*")


@patch("pangolin_client.PangolinClient")
def test_an_absent_domain_is_refused_by_name(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = None

    with pytest.raises(OperationError, match="runboat.example.com"):
        _ensure()


@patch("pangolin_client.PangolinClient")
def test_an_absent_site_is_refused_by_name(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = _make_domain()
    client_instance.get_site_by_name.return_value = None

    with pytest.raises(OperationError, match="runboat"):
        _ensure()


@patch("pangolin_client.PangolinClient")
def test_present_false_removes_the_target_before_the_resource(mock_client):
    """
    A target outliving its resource would be orphaned: the resource is what the API lists
    them by.
    """
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = _make_domain()
    client_instance.get_site_by_name.return_value = _make_site(site_id=1)
    client_instance.get_resource_by_nice_id.return_value = _make_resource(resource_id=7)
    client_instance.list_targets.return_value = [_make_target(target_id=99, site_id=1, ip="127.0.0.1", port=80)]

    _ensure(present=False)

    client_instance.delete_target.assert_called_once_with(99)
    client_instance.delete_resource.assert_called_once_with(7)
    assert not client_instance.create_resource.called


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_present_false_noops_when_the_resource_is_already_absent(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = _make_domain()
    client_instance.get_site_by_name.return_value = _make_site()
    client_instance.get_resource_by_nice_id.return_value = None

    commands = list(
        pangolin_http_resource._inner(
            API_URL,
            API_KEY,
            ORG_ID,
            BASE_DOMAIN,
            SITE_NAME,
            "runboat-builds",
            subdomain="*",
            ip="127.0.0.1",
            port=80,
            present=False,
        )
    )

    assert commands == []
    mock_host.noop.assert_called_once()


# ---------------------------------------------------------------------------
# Secrets in the operation's own output
#
# pyinfra prints an operation's arguments in the "Detected changes" table, and a FunctionCommand
# prints its own when it fails. A caller that wraps the key in HiddenValue gets `*MASKED*` in both;
# what reaches the API is still the real value.
# ---------------------------------------------------------------------------


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_a_wrapped_api_key_is_masked_where_the_operation_is_shown(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_site_by_name.return_value = None

    commands = list(pangolin_site._inner(API_URL, HiddenValue(API_KEY), ORG_ID, "acme-dev"))

    # The command that carries the key is what would be printed on failure.
    assert API_KEY not in repr(commands[0])
    assert "*MASKED*" in repr(commands[0])
    # And the client still got the real thing.
    mock_client.assert_called_once_with(base_url=API_URL, api_key=API_KEY)


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_a_plain_api_key_still_works(mock_client, mock_host):
    """
    A caller with nothing to hide should not have to wrap anything.
    """
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_site_by_name.return_value = None

    commands = list(pangolin_site._inner(API_URL, API_KEY, ORG_ID, "acme-dev"))

    assert len(commands) == 1
    mock_client.assert_called_once_with(base_url=API_URL, api_key=API_KEY)


# ---------------------------------------------------------------------------
# pangolin_domain operation
# ---------------------------------------------------------------------------


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_domain_noops_when_already_present(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = _make_domain()

    commands = list(pangolin_domain._inner(API_URL, API_KEY, ORG_ID, BASE_DOMAIN))

    assert commands == []
    mock_host.noop.assert_called_once()


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_domain_yields_create_command_when_absent(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = None

    commands = list(pangolin_domain._inner(API_URL, API_KEY, ORG_ID, BASE_DOMAIN, type="exact"))

    assert len(commands) == 1
    cmd = commands[0]
    assert isinstance(cmd, FunctionCommand)
    assert cmd.function is _pangolin_create_domain
    assert cmd.args[2] == ORG_ID
    assert cmd.args[3] == BASE_DOMAIN
    assert cmd.args[4] == "exact"
    client_instance.get_domain_by_base.assert_called_once_with(ORG_ID, BASE_DOMAIN)


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_domain_yields_delete_command_when_present_false(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = _make_domain()

    commands = list(pangolin_domain._inner(API_URL, API_KEY, ORG_ID, BASE_DOMAIN, present=False))

    assert len(commands) == 1
    cmd = commands[0]
    assert isinstance(cmd, FunctionCommand)
    assert cmd.function is _pangolin_delete_domain
    assert cmd.args[3] == DOMAIN_ID


@patch("pyinfra_pangolin_kit.operations.host")
@patch("pangolin_client.PangolinClient")
def test_pangolin_domain_noops_delete_when_already_absent(mock_client, mock_host):
    mock_host.noop = MagicMock()
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.get_domain_by_base.return_value = None

    commands = list(pangolin_domain._inner(API_URL, API_KEY, ORG_ID, BASE_DOMAIN, present=False))

    assert commands == []
    mock_host.noop.assert_called_once()


@patch("pangolin_client.PangolinClient")
def test_pangolin_create_domain_passes_the_request(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value

    _pangolin_create_domain(API_URL, API_KEY, ORG_ID, BASE_DOMAIN, "wildcard")

    client_instance.create_domain.assert_called_once()
    assert client_instance.create_domain.call_args.args[0] == ORG_ID
    request = client_instance.create_domain.call_args.args[1]
    assert request.base_domain == BASE_DOMAIN
    assert request.type == "wildcard"


@patch("pangolin_client.PangolinClient")
def test_pangolin_delete_domain_calls_delete_domain(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value

    _pangolin_delete_domain(API_URL, API_KEY, ORG_ID, DOMAIN_ID)

    client_instance.delete_domain.assert_called_once_with(ORG_ID, DOMAIN_ID)


# ---------------------------------------------------------------------------
# pangolin_blueprint operation
# ---------------------------------------------------------------------------

BLUEPRINT_YAML = """\
public-resources:
  acme:
    name: Acme
    protocol: http
    full-domain: acme.example.com
    targets:
      - site: acme-dev
        ip: 10.0.0.5
        port: 8069
        method: http
"""


@patch("pyinfra_pangolin_kit.operations.host")
def test_pangolin_blueprint_yields_a_function_command(mock_host):
    commands = list(pangolin_blueprint._inner(API_URL, API_KEY, ORG_ID, BLUEPRINT_YAML))

    assert len(commands) == 1
    cmd = commands[0]
    assert isinstance(cmd, FunctionCommand)
    assert cmd.function is _pangolin_apply_blueprint
    assert cmd.args[2] == ORG_ID
    assert cmd.args[3] == BLUEPRINT_YAML


@patch("pangolin_client.PangolinClient")
def test_pangolin_apply_blueprint_translates_site_names(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value
    site = _make_site(nice_id="acme-dev-nice")
    site.name = "acme-dev"
    client_instance.list_sites.return_value = [site]
    client_instance.list_resources.return_value = []

    _pangolin_apply_blueprint(API_URL, API_KEY, ORG_ID, BLUEPRINT_YAML)

    blueprint = client_instance.apply_blueprint.call_args.args[1]
    target = blueprint["public-resources"]["acme"]["targets"][0]
    assert target["site"] == "acme-dev-nice"


@patch("pangolin_client.PangolinClient")
def test_pangolin_apply_blueprint_drops_resources_that_already_exist(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.list_sites.return_value = []
    client_instance.list_resources.return_value = [_make_resource(nice_id="existing", full_domain="acme.example.com")]

    _pangolin_apply_blueprint(
        API_URL,
        API_KEY,
        ORG_ID,
        "public-resources:\n  acme:\n    full-domain: acme.example.com\n  other:\n    full-domain: other.example.com\n",
    )

    blueprint = client_instance.apply_blueprint.call_args.args[1]
    assert "acme" not in blueprint["public-resources"]
    assert "other" in blueprint["public-resources"]


@patch("pangolin_client.PangolinClient")
def test_pangolin_apply_blueprint_skips_the_call_when_nothing_remains(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.list_sites.return_value = []
    client_instance.list_resources.return_value = [_make_resource(nice_id="existing", full_domain="acme.example.com")]

    _pangolin_apply_blueprint(
        API_URL,
        API_KEY,
        ORG_ID,
        "public-resources:\n  acme:\n    full-domain: acme.example.com\n",
    )

    client_instance.apply_blueprint.assert_not_called()


@patch("pangolin_client.PangolinClient")
def test_pangolin_apply_blueprint_skips_an_empty_blueprint(mock_client):
    client_instance = mock_client.return_value.__enter__.return_value
    client_instance.list_sites.return_value = []
    client_instance.list_resources.return_value = []

    _pangolin_apply_blueprint(API_URL, API_KEY, ORG_ID, "public-resources: {}\nprivate-resources: {}\n")

    client_instance.apply_blueprint.assert_not_called()
