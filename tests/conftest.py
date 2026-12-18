"""Development-only binding to the actual Core SDK graph; never shipped in DLC."""

import importlib
import importlib.util
import os
import sys
from pathlib import Path

CORE = Path(
    os.environ.get(
        "YGL_CORE_ROOT",
        Path(__file__).resolve().parents[2] / "astrbot_plugin_yomihime_game_link",
    )
).resolve()
spec = importlib.util.spec_from_file_location(
    "sl07_core", CORE / "__init__.py", submodule_search_locations=[str(CORE)]
)
assert spec is not None and spec.loader is not None
package = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = package
spec.loader.exec_module(package)
api = importlib.import_module("sl07_core.yomihime_game_link_sdk")
# Core's own fixtures import ygl_test_subject. Use the same checkout and
# SDK module identities for every DLC consumer, including nested imports.
sys.modules["ygl_test_subject"] = package
aliases = (
    "yomihime_game_link_sdk",
    "packages.steam_dlc._api_v2",
    "ygl_test_subject.yomihime_game_link_sdk",
)
for alias in aliases:
    sys.modules[alias] = api
for name in (
    "cards",
    "contexts",
    "declarations",
    "display",
    "errors",
    "host",
    "jobs",
    "results",
    "services",
    "storage",
    "subscriptions",
    "version",
):
    module = importlib.import_module(f"sl07_core.yomihime_game_link_sdk.{name}")
    for alias in aliases:
        sys.modules[f"{alias}.{name}"] = module
