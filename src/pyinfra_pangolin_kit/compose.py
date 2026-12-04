"""
Patch an existing Docker Compose file with the Newt service.

The compose file belongs to the user: it usually carries comments, and often anchors. The
merge therefore uses ruamel.yaml's round-trip loader and dumper, which preserve both,
instead of PyYAML, which would silently rewrite the file.
"""

from __future__ import annotations

from collections.abc import Iterable, MutableMapping, MutableSequence
from io import StringIO
from typing import Any

from pyinfra.api import OperationError
from ruamel.yaml import YAML

# ruamel's round-trip representer keeps mapping order by design ("no sorting"),
# so there is no sort_keys to disable: setting one would be a silent no-op.
_YAML = YAML()
_YAML.preserve_quotes = True
_YAML.explicit_start = False
_YAML.explicit_end = False


def load_compose(text: str, path: str) -> MutableMapping[str, Any]:
    """
    Load *text* as a compose mapping, or fail with the file name.

    + text: the compose file contents.
    + path: the compose path, used in error messages.
    """
    try:
        data = _YAML.load(text)
    except Exception as exc:  # noqa: BLE001 - surface the parser error with the path
        raise OperationError(f"Cannot parse {path}: {exc}") from exc
    if not isinstance(data, MutableMapping):
        raise OperationError(f"Compose file {path} is empty or is not a YAML mapping")
    return data


def load_service(fragment: str, path: str) -> MutableMapping[str, Any]:
    """
    Load the rendered Newt service fragment.

    + fragment: YAML emitted by :func:`render_newt_service_yaml`.
    + path: the compose path, used in error messages.
    """
    try:
        data = _YAML.load(fragment)
    except Exception as exc:  # noqa: BLE001 - surface the parser error with the path
        raise OperationError(f"Cannot parse the Newt service for {path}: {exc}") from exc
    if not isinstance(data, MutableMapping):
        raise OperationError(f"Could not parse the Newt service for {path}")
    return data


def dump_compose(data: MutableMapping[str, Any]) -> str:
    """
    Render *data* while preserving comments, anchors and key order.
    """
    buffer = StringIO()
    _YAML.dump(data, buffer)
    return buffer.getvalue()


def attach_network(
    service: MutableMapping[str, Any],
    network: str,
    *,
    service_name: str,
    path: str,
) -> None:
    """
    Attach *service* to *network*, accepting both Compose network syntaxes.

    ``networks`` is either a list of names or a mapping of names to options
    (aliases, static addresses, ...). Both are valid; appending to the mapping
    would raise, and ``network_mode`` is mutually exclusive with ``networks``.

    + service: the service mapping, modified in place.
    + network: the network name.
    + service_name: the service name, used in error messages.
    + path: the compose path, used in error messages.
    """
    if not isinstance(service, MutableMapping):
        raise OperationError(f"Service {service_name!r} in {path} is not a YAML mapping")
    if service.get("network_mode") is not None:
        raise OperationError(
            f"Service {service_name!r} in {path} uses network_mode; it cannot also join the {network!r} network"
        )

    networks = service.get("networks")
    if networks is None:
        service["networks"] = [network]
    elif isinstance(networks, MutableSequence):
        if network not in networks:
            networks.append(network)
    elif isinstance(networks, MutableMapping):
        networks.setdefault(network, {})
    else:
        raise OperationError(f"Service {service_name!r} in {path} has an unsupported networks value")


def merge_newt(
    compose_data: MutableMapping[str, Any],
    service_data: MutableMapping[str, Any],
    *,
    newt_name: str,
    target_network: str | None,
    target_services: Iterable[str],
    extra_networks: Iterable[str],
    path: str,
) -> None:
    """
    Merge the Newt service and its networks into *compose_data*, in place.

    An existing service with the same name is overwritten. ``target_network`` is
    created inside the compose mapping and attached to Newt and its target services
    (every name must exist); ``extra_networks`` are only declared ``external: true``.

    + compose_data: the loaded compose mapping, modified in place.
    + service_data: the rendered Newt service mapping.
    + newt_name: the service key and container name of Newt.
    + target_network: a dedicated network to create and attach, or ``None``.
    + target_services: existing services to attach to *target_network*.
    + extra_networks: external networks to declare and attach to Newt.
    + path: the compose path, used in error messages.
    """
    services = compose_data.setdefault("services", {})
    if not isinstance(services, MutableMapping):
        raise OperationError(f"'services' in {path} is not a mapping")
    for name, config in service_data.items():
        services[name] = config

    extra = tuple(extra_networks)
    if target_network is None and not extra:
        return

    networks = compose_data.setdefault("networks", {})
    if not isinstance(networks, MutableMapping):
        raise OperationError(f"'networks' in {path} is not a mapping")

    if target_network is not None:
        networks.setdefault(target_network, {})
        attach_network(services[newt_name], target_network, service_name=newt_name, path=path)

        missing = [name for name in target_services if name not in services]
        if missing:
            raise OperationError(f"Target service(s) not found in {path}: {', '.join(sorted(missing))}")
        for name in target_services:
            attach_network(services[name], target_network, service_name=name, path=path)

    for network in extra:
        networks.setdefault(network, {"external": True, "name": network})
