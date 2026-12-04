"""
Host-side Newt operations and controller-side Pangolin API provisioning.

``newt_binary`` and ``compose_newt`` run on the target host. The ``pangolin_*`` operations
talk to the Integration API from the pyinfra process: read-only lookups happen during
assembly, mutations are emitted as ``FunctionCommand``s.
"""

from __future__ import annotations

import shlex
from collections.abc import Generator, Iterable
from typing import TYPE_CHECKING, Any

from pyinfra import host
from pyinfra.api import FunctionCommand, HiddenValue, OperationError, StringCommand, operation

from pyinfra_pangolin_kit.facts import NewtVersion
from pyinfra_pangolin_kit.models import (
    DEFAULT_NEWT_BINARY_PATH,
    DEFAULT_NEWT_BINARY_STATE_DIR,
    DEFAULT_NEWT_CONTAINER_NAME,
    DEFAULT_NEWT_VERSION,
    DEFAULT_NEWT_WORKDIR,
    MINIMAL_BLUEPRINT,
    NewtRuntimeConfig,
    unmask,
)
from pyinfra_pangolin_kit.renderers import render_newt_config_json, render_newt_env

if TYPE_CHECKING:
    from pangolin_client import PangolinClient, Resource


def _build_install_newt_script(
    *,
    version: str,
    binary_path: str = DEFAULT_NEWT_BINARY_PATH,
    state_dir: str = DEFAULT_NEWT_BINARY_STATE_DIR,
) -> str:
    version_marker = shlex.quote(f"{state_dir}/installed-version")
    quoted_binary_path = shlex.quote(binary_path)
    quoted_state_dir = shlex.quote(state_dir)
    # The version lands in a URL the shell reads, so it goes through the same quoting as every
    # other path here — and as its own shell word, which the shell's own concatenation joins to the
    # asset that follows.
    quoted_url = shlex.quote(f"https://github.com/fosrl/newt/releases/download/{version}/")

    return f"""
set -eu
mkdir -p {quoted_state_dir}
mkdir -p "$(dirname {quoted_binary_path})"
arch="$(uname -m)"
case "$arch" in
  x86_64|amd64) asset="newt_linux_amd64" ;;
  aarch64|arm64) asset="newt_linux_arm64" ;;
  armv7l|armv7) asset="newt_linux_arm32" ;;
  armv6l) asset="newt_linux_arm32v6" ;;
  riscv64) asset="newt_linux_riscv64" ;;
  *)
    echo "Unsupported Newt architecture: $arch" >&2
    exit 1
    ;;
esac

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
curl -fsSL -o "$tmp" {quoted_url}"${{asset}}"
install -m 0755 "$tmp" {quoted_binary_path}
printf '%s\\n' {shlex.quote(version)} > {version_marker}
"""


@operation()
def newt_binary(
    version: str,
    *,
    binary_path: str = DEFAULT_NEWT_BINARY_PATH,
    state_dir: str = DEFAULT_NEWT_BINARY_STATE_DIR,
    present: bool = True,
):
    """
    Install or remove the Newt binary from the GitHub release assets.

    + version: Newt release to install (e.g. ``"1.10.4"``)
    + binary_path: destination binary path
    + state_dir: directory holding the installed-version marker
    + present: when False, remove the binary and its state directory
    """
    current_version = host.get_fact(NewtVersion, binary_path=binary_path)

    if present:
        if current_version == version:
            host.noop(f"Newt {version} already installed at {binary_path}")
            return

        yield StringCommand(
            _build_install_newt_script(
                version=version,
                binary_path=binary_path,
                state_dir=state_dir,
            )
        )
        return

    if current_version is None:
        host.noop(f"Newt is already absent from {binary_path}")
        return

    quoted_binary_path = shlex.quote(binary_path)
    quoted_state_dir = shlex.quote(state_dir)
    yield StringCommand(f"rm -f {quoted_binary_path}")
    yield StringCommand(f"rm -rf {quoted_state_dir}")


# ---------------------------------------------------------------------------
# Pangolin API operations (controller-side provisioning)
# ---------------------------------------------------------------------------


def _pangolin_create_site(api_url: str, api_key: str | HiddenValue, org_id: str, name: str, nice_id: str) -> None:
    """
    Ensure the site exists (FunctionCommand body).
    """
    from pangolin_client import PangolinClient

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        client.ensure_site(org_id, name=name, nice_id=nice_id)


def _pangolin_delete_site(api_url: str, api_key: str | HiddenValue, site_id: int) -> None:
    """
    Delete a site by id (FunctionCommand body).
    """
    from pangolin_client import PangolinClient

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        client.delete_site(site_id)


def _pangolin_create_resource(
    api_url: str, api_key: str | HiddenValue, org_id: str, name: str, domain_id: str, subdomain: str | None
) -> None:
    """
    Create a public resource (FunctionCommand body; the API assigns the niceId).
    """
    from pangolin_client import CreateResourceRequest, PangolinClient

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        client.create_resource(org_id, CreateResourceRequest(name=name, domain_id=domain_id, subdomain=subdomain))


def _pangolin_delete_resource(api_url: str, api_key: str | HiddenValue, resource_id: int) -> None:
    """
    Delete a resource by id (FunctionCommand body).
    """
    from pangolin_client import PangolinClient

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        client.delete_resource(resource_id)


def _pangolin_create_target(
    api_url: str, api_key: str | HiddenValue, resource_id: int, site_id: int, ip: str, port: int, method: str
) -> None:
    """
    Attach a backend target to a resource (FunctionCommand body).
    """
    from pangolin_client import CreateTargetRequest, PangolinClient

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        client.create_target(
            resource_id,
            CreateTargetRequest(site_id=site_id, ip=ip, port=port, method=method),
        )


def _pangolin_delete_target(api_url: str, api_key: str | HiddenValue, target_id: int) -> None:
    """
    Delete a target by id (FunctionCommand body).
    """
    from pangolin_client import PangolinClient

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        client.delete_target(target_id)


def _full_domain(base_domain: str, subdomain: str | None) -> str:
    """
    Return the published hostname for a resource.

    + base_domain: the domain the resource hangs under
    + subdomain: optional leftmost label(s); ``None`` publishes the bare domain
    """
    normalized = (subdomain or "").strip()
    return f"{normalized}.{base_domain}" if normalized else base_domain


def _list_all_resources(client: PangolinClient, org_id: str, *, page_size: int = 100) -> list[Resource]:
    """
    List every resource in the organisation, following the API pagination.

    The API defaults to the first 100 resources; a lookup that only reads page one
    silently stops finding resources once an organisation grows past that.
    """
    resources: list[Resource] = []
    page = 1
    while True:
        batch = client.list_resources(org_id, page_size=page_size, page=page)
        resources.extend(batch)
        if len(batch) < page_size:
            return resources
        page += 1


def _domain_base_domain(client: PangolinClient, org_id: str, domain_id: str) -> str | None:
    """
    Return the base domain for *domain_id*, or ``None`` when it no longer exists.
    """
    for domain in client.list_domains(org_id):
        if domain.domain_id == domain_id:
            return domain.base_domain
    return None


def _find_resource(
    client: PangolinClient,
    org_id: str,
    *,
    nice_id: str | None = None,
    base_domain: str | None = None,
    subdomain: str | None = None,
    name: str | None = None,
    name_policy: str = "exact",
) -> Resource | None:
    """
    Find a resource by its stable identity when the server-generated niceId is unknown.

    Pangolin does not accept a caller-provided niceId on creation; the API generates a
    random one. A lookup by niceId therefore only works for resources created elsewhere.
    The fallbacks are the published full domain, then the display name plus subdomain.

    + nice_id: optional lookup hint, tried first
    + base_domain: when set, match the computed full domain
    + subdomain: leftmost label(s) used with *base_domain* and the name fallback
    + name: display name used by the name fallback
    + name_policy: ``exact`` requires the same subdomain; ``drift`` returns a unique
      same-name resource even when its subdomain differs, so the caller can raise its
      own "the API cannot move a resource" error
    """
    if name_policy not in {"exact", "drift"}:
        raise ValueError(f"unsupported name policy {name_policy!r}")

    if nice_id:
        found = client.get_resource_by_nice_id(org_id, nice_id)
        if found is not None:
            return found

    resources = _list_all_resources(client, org_id)

    if base_domain is not None:
        wanted = _full_domain(base_domain, subdomain)
        matches = [resource for resource in resources if resource.full_domain == wanted]
        if len(matches) > 1:
            raise OperationError(
                f"Several Pangolin resources share the full domain {wanted!r}; "
                "delete the duplicates before running again."
            )
        if matches:
            return matches[0]

    if name is None:
        return None

    exact = [
        resource
        for resource in resources
        if resource.name == name and (resource.subdomain or None) == (subdomain or None)
    ]
    if len(exact) > 1:
        raise OperationError(
            f"Several Pangolin resources are named {name!r} with subdomain {subdomain!r}; "
            "delete the duplicates before running again."
        )
    if exact:
        return exact[0]

    if name_policy == "drift":
        drifted = [resource for resource in resources if resource.name == name]
        if len(drifted) > 1:
            raise OperationError(
                f"Several Pangolin resources are named {name!r}; delete the duplicates before running again."
            )
        return drifted[0] if drifted else None

    return None


# None of the operations below takes a parameter called ``name``, and none of them can.
#
# ``name`` is a pyinfra global argument — it is what names an operation in the output — and
# ``pop_global_arguments`` removes it from the keyword arguments before the function body runs. An
# operation declaring its own ``name`` therefore never receives it: ``pangolin_site(..., name="x")``
# fails with "missing 1 required positional argument: 'name'", pointing at the signature rather than
# at the keyword that was silently taken. Every parameter that would have been called ``name`` is
# spelled out instead — ``site_name``, ``resource_name`` — and a test keeps it that way.


@operation()
def pangolin_site(
    api_url: str,
    api_key: str | HiddenValue,
    org_id: str,
    site_name: str,
    nice_id: str | None = None,
    *,
    present: bool = True,
):
    """
    Ensure a Pangolin site (Newt tunnel) is present or absent via the Pangolin API.

    + api_url: base URL of the Pangolin API (e.g. https://api.example.com/v1)
    + api_key: bearer token for authentication
    + org_id: organisation identifier
    + site_name: display name for the site; this is the lookup key
    + nice_id: accepted for compatibility, but the Pangolin API generates the
      site's niceId and does not persist a caller-supplied value
    + present: when False, delete the site if it exists
    """
    from pangolin_client import PangolinClient

    nice_id = nice_id or site_name

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        existing = client.get_site_by_name(org_id, site_name)

    if present:
        if existing is not None:
            host.noop(f"Pangolin site {site_name!r} already exists")
            return
        yield FunctionCommand(_pangolin_create_site, [api_url, api_key, org_id, site_name, nice_id], {})
    else:
        if existing is None:
            host.noop(f"Pangolin site {site_name!r} already absent")
            return
        yield FunctionCommand(_pangolin_delete_site, [api_url, api_key, existing.site_id], {})


@operation()
def pangolin_resource(
    api_url: str,
    api_key: str | HiddenValue,
    org_id: str,
    resource_name: str,
    domain_id: str,
    nice_id: str | None = None,
    *,
    subdomain: str | None = None,
    present: bool = True,
):
    """
    Ensure a Pangolin public resource is present or absent.

    The resource is looked up by the optional ``nice_id`` hint, then by the full
    domain derived from ``domain_id`` and ``subdomain``, then by display name plus
    subdomain. The Pangolin API generates the actual niceId on creation, so the
    niceId lookup alone would not make the operation idempotent.

    + api_url: base URL of the Pangolin API
    + api_key: bearer token for authentication
    + org_id: organisation identifier
    + resource_name: display name for the resource; also the name fallback
    + domain_id: domain to attach the resource to
    + nice_id: optional lookup hint, tried first; not persisted by the API
    + subdomain: subdomain prefix for the resource URL
    + present: when False, delete the resource found by the lookup
    """
    from pangolin_client import PangolinClient

    lookup_nice_id = nice_id or resource_name

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        base_domain = _domain_base_domain(client, org_id, domain_id)
        existing = _find_resource(
            client,
            org_id,
            nice_id=lookup_nice_id,
            base_domain=base_domain,
            subdomain=subdomain,
            name=resource_name,
            name_policy="exact",
        )

    if present:
        if existing is not None:
            host.noop(f"Pangolin resource {resource_name!r} already exists")
            return
        yield FunctionCommand(
            _pangolin_create_resource, [api_url, api_key, org_id, resource_name, domain_id, subdomain], {}
        )
    else:
        if existing is None:
            host.noop(f"Pangolin resource {resource_name!r} is already absent")
            return
        yield FunctionCommand(_pangolin_delete_resource, [api_url, api_key, existing.resource_id], {})


@operation()
def pangolin_target(
    api_url: str,
    api_key: str | HiddenValue,
    resource_id: int,
    site_id: int,
    ip: str,
    port: int,
    *,
    method: str = "http",
    present: bool = True,
):
    """
    Ensure a Pangolin backend target is attached to a resource.

    The identity is ``(site_id, ip, port)``. ``method`` is create-only: changing it
    on an existing target is not reconciled and the operation reports a no-op.

    + api_url: base URL of the Pangolin API
    + api_key: bearer token for authentication
    + resource_id: numeric ID of the resource to attach the target to
    + site_id: numeric ID of the Newt site routing traffic to this target
    + ip: target IP address or hostname (within the Newt tunnel)
    + port: target port number
    + method: proxy method (http, https, tcp, udp), used only on creation
    + present: when False, remove the matching target if it exists
    """
    from pangolin_client import PangolinClient

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        targets = client.list_targets(resource_id)

    existing = next(
        (t for t in targets if t.site_id == site_id and t.ip == ip and t.port == port),
        None,
    )

    if present:
        if existing is not None:
            host.noop(f"Pangolin target {ip}:{port} already exists on resource {resource_id}")
            return
        yield FunctionCommand(_pangolin_create_target, [api_url, api_key, resource_id, site_id, ip, port, method], {})
    else:
        if existing is None:
            host.noop(f"Pangolin target {ip}:{port} already absent from resource {resource_id}")
            return
        yield FunctionCommand(_pangolin_delete_target, [api_url, api_key, existing.target_id], {})


def _pangolin_ensure_http_resource(
    api_url: str,
    api_key: str | HiddenValue,
    org_id: str,
    base_domain: str,
    site_name: str,
    resource_name: str,
    subdomain: str | None,
    ip: str,
    port: int,
    method: str,
    present: bool,
) -> None:
    """
    Ensure one HTTP resource and its backend target, resolving the ids along the way.

    The whole chain runs in one call because each id is only knowable once the object
    before it exists, and a resource's id is what the target needs: splitting this across
    operations would ask for an id that no earlier operation can have produced.

    Resource identity follows ``_find_resource`` (niceId hint, full domain, name). A
    resource found under the same name with a different subdomain raises instead of being
    silently kept. ``present=False`` removes the matching target first, then the resource.
    """
    from pangolin_client import CreateResourceRequest, CreateTargetRequest, PangolinClient

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        domain = client.get_domain_by_base(org_id, base_domain)
        if domain is None:
            raise OperationError(
                f"Pangolin domain {base_domain!r} does not exist. Create it before the resources that hang under it."
            )
        site = client.get_site_by_name(org_id, site_name)
        if site is None:
            raise OperationError(
                f"Pangolin site {site_name!r} does not exist. A resource without a site has nowhere to route to."
            )

        resource = _find_resource(
            client,
            org_id,
            nice_id=resource_name,
            base_domain=base_domain,
            subdomain=subdomain,
            name=resource_name,
            name_policy="drift",
        )

        if not present:
            if resource is None:
                print(f"[pangolin] resource {resource_name!r} is already absent")
                return
            for target in client.list_targets(resource.resource_id):
                if (target.site_id, target.ip, target.port) == (site.site_id, ip, port):
                    client.delete_target(target.target_id)
                    print(f"[pangolin] removed target {ip}:{port} from resource {resource_name!r}")
            client.delete_resource(resource.resource_id)
            print(f"[pangolin] deleted resource {resource_name!r}")
            return

        if resource is None:
            resource = client.create_resource(
                org_id,
                CreateResourceRequest(name=resource_name, domain_id=domain.domain_id, subdomain=subdomain),
            )
            print(f"[pangolin] created resource {resource_name!r} → resourceId={resource.resource_id}")
        elif (resource.subdomain or None) != (subdomain or None):
            # The API has no way to move a resource to another hostname, and the hostname is the
            # whole point of the resource: keeping the old one silently would leave a deployment
            # that looks applied and answers at the wrong address.
            raise OperationError(
                f"Pangolin resource {resource_name!r} exists with subdomain {resource.subdomain!r}, not "
                f"{subdomain!r}. The API does not move a resource between hostnames: delete it "
                "deliberately and run again."
            )

        targets = client.list_targets(resource.resource_id)
        if any((t.site_id, t.ip, t.port) == (site.site_id, ip, port) for t in targets):
            print(f"[pangolin] target {ip}:{port} is already on resource {resource_name!r}")
            return

        client.create_target(
            resource.resource_id,
            CreateTargetRequest(site_id=site.site_id, ip=ip, port=port, method=method),
        )
        print(f"[pangolin] attached target {ip}:{port} to resource {resource_name!r}")


@operation()
def pangolin_http_resource(
    api_url: str,
    api_key: str | HiddenValue,
    org_id: str,
    base_domain: str,
    site_name: str,
    resource_name: str,
    *,
    subdomain: str | None = None,
    ip: str,
    port: int,
    method: str = "http",
    present: bool = True,
):
    """
    Ensure a public HTTP resource and its target exist, in one operation.

    The pieces this composes — :func:`pangolin_resource` and :func:`pangolin_target` — take the
    numeric ids their callers cannot know in advance. This one resolves them by name: the domain
    by ``base_domain``, the site by ``site_name``, the resource by ``resource_name``. The domain is matched
    on its own value and never through the blueprint endpoint, which picks the wrong parent when
    two domains share a suffix (``runboat.example.com`` beside ``runboat-dev.example.com``).

    A *subdomain* of ``"*"`` publishes every name under the domain, and ``"*.mail"`` every name
    under ``mail.<domain>``; the API accepts both, each with its own certificate. A wildcard
    certificate covers one label only, so ``*.example.com`` does not answer for
    ``build.mail.example.com`` — the second resource is what serves those.

    + api_url: base URL of the Pangolin API (e.g. https://api.example.com/v1)
    + api_key: bearer token for authentication
    + org_id: organisation identifier
    + base_domain: the domain the resource hangs under, e.g. ``runboat.example.com``
    + site_name: display name of the Newt site that routes traffic to the target
    + resource_name: display name of the resource; also the name fallback for the
      lookup. The Pangolin API generates the resource niceId, so this is not one.
    + subdomain: leftmost label(s) of the published hostname; ``None`` publishes the bare domain,
      ``"*"`` and ``"*.label"`` publish wildcards
    + ip: address of the target within the Newt tunnel
    + port: port of the target
    + method: proxy method (http, https, tcp, udp); create-only
    + present: when False, remove the matching target and the resource found by
      niceId, full domain or name. This is destructive for resources created by
      earlier versions that a niceId lookup missed.
    """
    from pangolin_client import PangolinClient

    # A peek, only to report the no-op case accurately: the command below re-resolves everything
    # because by its turn the domain or the site may have been created by an earlier operation.
    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        domain = client.get_domain_by_base(org_id, base_domain)
        site = client.get_site_by_name(org_id, site_name)
        resource = _find_resource(
            client,
            org_id,
            nice_id=resource_name,
            base_domain=base_domain,
            subdomain=subdomain,
            name=resource_name,
            name_policy="drift",
        )
        targets = client.list_targets(resource.resource_id) if resource is not None else []

    target_present = site is not None and any((t.site_id, t.ip, t.port) == (site.site_id, ip, port) for t in targets)

    if not present:
        if resource is None:
            host.noop(f"Pangolin resource {resource_name!r} is already absent")
            return
    elif domain is not None and site is not None and resource is not None and target_present:
        host.noop(f"Pangolin resource {resource_name!r} and its target {ip}:{port} already exist")
        return

    yield FunctionCommand(
        _pangolin_ensure_http_resource,
        [api_url, api_key, org_id, base_domain, site_name, resource_name, subdomain, ip, port, method, present],
        {},
    )


# ---------------------------------------------------------------------------
# Domain operations
# ---------------------------------------------------------------------------


def _pangolin_create_domain(api_url: str, api_key: str | HiddenValue, org_id: str, base_domain: str, type: str) -> None:
    from pangolin_client import CreateDomainRequest, PangolinClient

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        client.create_domain(org_id, CreateDomainRequest(base_domain=base_domain, type=type))


def _pangolin_delete_domain(api_url: str, api_key: str | HiddenValue, org_id: str, domain_id: str) -> None:
    from pangolin_client import PangolinClient

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        client.delete_domain(org_id, domain_id)


@operation()
def pangolin_domain(
    api_url: str,
    api_key: str | HiddenValue,
    org_id: str,
    base_domain: str,
    *,
    type: str = "wildcard",
    present: bool = True,
):
    """
    Ensure a Pangolin domain is present or absent for the organisation.

    The domain is looked up by ``base_domain``. ``type`` is create-only: changing it
    on an existing domain is not reconciled.

    + api_url: base URL of the Pangolin API
    + api_key: bearer token for authentication
    + org_id: organisation identifier
    + base_domain: domain name (e.g. acme.ogesta.com)
    + type: domain type (wildcard or exact), used only on creation
    + present: when False, delete the domain if it exists
    """
    from pangolin_client import PangolinClient

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        existing = client.get_domain_by_base(org_id, base_domain)

    if present:
        if existing is not None:
            host.noop(f"Pangolin domain '{base_domain}' already exists")
            return
        yield FunctionCommand(_pangolin_create_domain, [api_url, api_key, org_id, base_domain, type], {})
    else:
        if existing is None:
            host.noop(f"Pangolin domain '{base_domain}' already absent")
            return
        yield FunctionCommand(_pangolin_delete_domain, [api_url, api_key, org_id, existing.domain_id], {})


# ---------------------------------------------------------------------------
# Blueprint operations
# ---------------------------------------------------------------------------


def _pangolin_apply_blueprint(api_url: str, api_key: str | HiddenValue, org_id: str, blueprint_yaml: str) -> None:
    """
    Apply a blueprint after translating site names and filtering existing resources.

    Target ``site`` values are display names; the API needs niceIds, so they are resolved
    against ``list_sites``. Resources whose ``full-domain`` already exists are dropped so
    a re-run does not create duplicates. An empty blueprint is not sent.
    """
    import yaml
    from pangolin_client import PangolinClient

    blueprint = yaml.safe_load(blueprint_yaml)

    with PangolinClient(base_url=api_url, api_key=unmask(api_key)) as client:
        # Resolve site names to niceIds in targets (API requires niceId)
        sites = client.list_sites(org_id)
        name_to_nice_id = {s.name: s.nice_id for s in sites if s.nice_id}

        for section in ("public-resources", "private-resources"):
            for _res_key, res in (blueprint.get(section) or {}).items():
                if not isinstance(res, dict):
                    continue
                for target in res.get("targets", []):
                    site_ref = target.get("site", "")
                    if site_ref in name_to_nice_id:
                        target["site"] = name_to_nice_id[site_ref]

        # Filter out resources that already exist (by full-domain) to make
        # blueprint application idempotent.
        existing_resources = _list_all_resources(client, org_id)
        existing_domains = {r.full_domain for r in existing_resources if r.full_domain}

        for section in ("public-resources", "private-resources"):
            section_data = blueprint.get(section)
            if not isinstance(section_data, dict):
                continue
            keys_to_remove = [
                key
                for key, res in section_data.items()
                if isinstance(res, dict) and res.get("full-domain") in existing_domains
            ]
            for key in keys_to_remove:
                del section_data[key]

        # Only apply if there are resources left to create
        has_resources = any(
            blueprint.get(s) for s in ("public-resources", "private-resources") if isinstance(blueprint.get(s), dict)
        )
        if has_resources:
            client.apply_blueprint(org_id, blueprint)


@operation()
def pangolin_blueprint(
    api_url: str,
    api_key: str | HiddenValue,
    org_id: str,
    blueprint_yaml: str,
):
    """
    Apply a YAML blueprint to the Pangolin organisation.

    Target ``site`` names are translated to niceIds, and resources whose
    ``full-domain`` already exists are skipped. An empty blueprint is a no-op.
    The YAML is parsed when the command executes, not while the deploy is assembled.

    + api_url: base URL of the Pangolin API
    + api_key: bearer token for authentication
    + org_id: organisation identifier
    + blueprint_yaml: YAML blueprint content string
    """
    yield FunctionCommand(_pangolin_apply_blueprint, [api_url, api_key, org_id, blueprint_yaml], {})


@operation()
def compose_newt(
    compose_path: str,
    *,
    pangolin_endpoint: str,
    newt_id: str,
    newt_secret: str | HiddenValue,
    newt_container_name: str = DEFAULT_NEWT_CONTAINER_NAME,
    newt_version: str = DEFAULT_NEWT_VERSION,
    newt_networks: str | Iterable[str] | None = None,
    newt_workdir: str = DEFAULT_NEWT_WORKDIR,
    newt_log_level: str = "INFO",
    newt_docker_socket: str | None = None,
    newt_enforce_network_validation: bool = False,
    newt_health_file: str | None = None,
    newt_updown_script: str | None = None,
    newt_target_network: str | None = None,
    newt_target_services: Iterable[str] | None = None,
    blueprint_contents: str | None = None,
) -> Generator[Any, None, None]:
    """
    Add a Newt container service to an existing ``docker-compose.yml``.

    This allows Newt to run as part of an existing stack (e.g. alongside Immich,
    Odoo) rather than in its own dedicated compose file. Newt joins the compose
    project's default network, enabling direct access to other services by name,
    or the networks it is explicitly given.

    The file is read and merged while the deploy is assembled, and comments,
    anchors and key order are preserved by ``ruamel.yaml``. An existing service
    with the same container name is overwritten. ``newt_networks`` are declared
    ``external: true`` but are **not** created; ``newt_target_network`` creates a
    network inside the compose file and attaches ``newt_target_services`` (every
    name must exist). The operation writes the compose, env, config and blueprint
    files and does **not** run ``docker compose``.

    A bare socket path is normalized to ``unix://...``; only the ``unix://`` form
    produces a container mount. ``tcp://...`` is written to the env file but not
    mounted. ``newt_enforce_network_validation`` needs a Docker socket.

    + compose_path: path to the existing ``docker-compose.yml`` file.
    + pangolin_endpoint: Pangolin server endpoint, e.g. ``wss://pangolin.example.com/tunnel``.
    + newt_id: Newt site ID.
    + newt_secret: Newt site secret. Pass a ``HiddenValue`` to keep it out of the
      operation output; a plain string is printed in the "Detected changes" table.
    + newt_container_name: name for the Newt container (default: ``newt``).
    + newt_version: Newt Docker image version (default: ``1.10.4``).
    + newt_networks: external Docker networks to attach and declare. When ``None``,
      Newt joins the compose project's default network.
    + newt_workdir: directory for Newt configuration files (default: ``/etc/newt``).
      The env, config and blueprint paths are derived from it.
    + newt_log_level: log verbosity level (default: ``INFO``).
    + newt_docker_socket: Docker socket path; a bare path is normalized to
      ``unix://`` and mounted, ``tcp://`` is not mounted.
    + newt_enforce_network_validation: enforce Docker network validation; requires
      a Docker socket.
    + newt_health_file: path to a health check file.
    + newt_updown_script: path to an up/down event script.
    + newt_target_network: name of a dedicated network for Newt. When specified, Newt
      and the target services are attached to this network.
    + newt_target_services: list of service names from the existing compose that should
      be attached to ``newt_target_network``. Every name must exist in the compose file.
      Only used when ``newt_target_network`` is set.
    + blueprint_contents: initial blueprint YAML content. When ``None``, a minimal
      empty blueprint is written.
    """
    from io import StringIO

    from pyinfra.facts.files import FileContents
    from pyinfra.operations import files

    from pyinfra_pangolin_kit.compose import dump_compose, load_compose, load_service, merge_newt
    from pyinfra_pangolin_kit.deploy import _coerce_list, _normalize_docker_socket, newt_managed_dirs
    from pyinfra_pangolin_kit.renderers import render_newt_service_yaml

    # Build runtime config
    config = NewtRuntimeConfig(
        pangolin_endpoint=pangolin_endpoint,
        newt_id=newt_id,
        newt_secret=unmask(newt_secret) if isinstance(newt_secret, HiddenValue) else newt_secret,
        newt_mode="container",
        newt_version=newt_version,
        newt_container_name=newt_container_name,
        newt_workdir=newt_workdir,
        newt_log_level=newt_log_level,
        newt_docker_socket=_normalize_docker_socket(newt_docker_socket),
        newt_enforce_network_validation=newt_enforce_network_validation,
        newt_health_file=newt_health_file,
        newt_updown_script=newt_updown_script,
        newt_networks=_coerce_list(newt_networks) if newt_networks is not None else (),
        newt_binary_path=DEFAULT_NEWT_BINARY_PATH,
        newt_env_path=f"{newt_workdir}/newt.env",
        newt_config_path=f"{newt_workdir}/config.json",
        newt_blueprint_path=f"{newt_workdir}/blueprint.yaml",
        newt_compose_path=compose_path,
        newt_service_name=newt_container_name,
        newt_binary_state_dir=DEFAULT_NEWT_BINARY_STATE_DIR,
        newt_target_network=newt_target_network,
        newt_target_services=_coerce_list(newt_target_services) if newt_target_services is not None else (),
    )

    # Validate and merge before yielding anything: a missing or malformed
    # compose must fail the deploy before a single file is written.
    compose_content = host.get_fact(FileContents, path=compose_path)
    if compose_content is None:
        raise OperationError(f"Compose file not found: {compose_path}")

    compose_data = load_compose("\n".join(compose_content), compose_path)
    merge_newt(
        compose_data,
        load_service(render_newt_service_yaml(config), compose_path),
        newt_name=config.newt_container_name,
        target_network=config.newt_target_network,
        target_services=config.newt_target_services,
        extra_networks=config.newt_networks,
        path=compose_path,
    )

    # The compose file belongs to an existing stack: create the Newt
    # directories, but never chmod the compose file's parent.
    for directory in newt_managed_dirs(config, include_compose_dir=False):
        yield from files.directory._inner(path=directory, mode="0750")

    # Everything below runs inside this operation, so it goes through the
    # `_inner` generators: calling a decorated operation from here is
    # forbidden by pyinfra ("Operation called within another operation").
    yield from files.put._inner(
        src=StringIO(blueprint_contents or MINIMAL_BLUEPRINT),
        dest=config.newt_blueprint_path,
        mode="0640",
        create_remote_dir=False,
    )
    yield from files.put._inner(
        src=StringIO(render_newt_env(config)),
        dest=config.newt_env_path,
        mode="0600",
        create_remote_dir=False,
    )
    yield from files.put._inner(
        src=StringIO(render_newt_config_json(config)),
        dest=config.newt_config_path,
        mode="0600",
        create_remote_dir=False,
    )
    yield from files.put._inner(
        src=StringIO(dump_compose(compose_data)),
        dest=compose_path,
        mode="0640",
        create_remote_dir=False,
    )
