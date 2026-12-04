"""
Operation signatures, checked against what pyinfra reserves.

``name`` is a pyinfra *global argument*: it is what names an operation in the output, and
``pop_global_arguments`` removes it from the keyword arguments before the function body
runs. An operation that declares its own ``name`` parameter therefore never receives it —
the call fails with "missing 1 required positional argument: 'name'", which points at the
signature rather than at the keyword that was silently taken.

It is also the only reserved name without a leading underscore, so it is the only one that
reads like an ordinary parameter. Three operations had it.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil

from pyinfra.api.arguments import all_global_arguments

import pyinfra_pangolin_kit

RESERVED = {name for name, _ in all_global_arguments()}


def _operations():
    """
    Every ``@operation``-decorated function the package exposes, by qualified name.

    Re-exported operations are skipped: ``newt.py`` re-exports the ones from ``operations.py``, and
    the same function would otherwise be checked twice under two names.
    """
    seen: set[int] = set()
    for module_info in pkgutil.iter_modules(pyinfra_pangolin_kit.__path__):
        module = importlib.import_module(f"pyinfra_pangolin_kit.{module_info.name}")
        for attribute, value in vars(module).items():
            inner = getattr(value, "_inner", None)
            if inner is None or id(inner) in seen:
                continue
            seen.add(id(inner))
            yield f"{module_info.name}.{attribute}", inner


def test_the_package_exposes_operations() -> None:
    """
    A guard on the guard: a scan that finds nothing passes the test below for the wrong
    reason.
    """
    assert len(list(_operations())) >= 6


def test_no_operation_declares_a_reserved_pyinfra_argument() -> None:
    for qualified, inner in _operations():
        clash = set(inspect.signature(inner).parameters) & RESERVED
        assert not clash, (
            f"{qualified} declares {sorted(clash)}, which pyinfra takes out of the keyword "
            "arguments before the operation runs — spell it differently (site_name, resource_name)."
        )
