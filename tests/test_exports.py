"""
Package-root export contract.
"""

from __future__ import annotations

from pyinfra.api import HiddenValue

import pyinfra_pangolin_kit


def test_the_package_exports_unmask_and_hides_private_helpers() -> None:
    assert pyinfra_pangolin_kit.unmask(HiddenValue("secret")) == "secret"
    assert "_build_runtime_config" not in pyinfra_pangolin_kit.__all__
    assert "_build_compose_project_command" not in pyinfra_pangolin_kit.__all__
    assert "_build_install_newt_script" not in pyinfra_pangolin_kit.__all__
