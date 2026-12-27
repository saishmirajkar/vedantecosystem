"""Registers every domain router under the versioned API prefix."""

from __future__ import annotations

import importlib

from fastapi import FastAPI

# (module path, attribute names) — modules are imported lazily so a missing optional module fails loudly here.
ROUTERS: list[tuple[str, tuple[str, ...]]] = [
    ("app.modules.platform_core.router", ("auth_router", "core_router", "system_router")),
]

OPTIONAL_ROUTERS: list[tuple[str, tuple[str, ...]]] = [
    ("app.modules.billing.router", ("router",)),
    ("app.modules.property.router", ("router",)),
    ("app.modules.community.router", ("router",)),
    ("app.modules.essential_services.router", ("router",)),
    ("app.modules.household.router", ("router",)),
    ("app.modules.concierge.router", ("router",)),
    ("app.modules.reports.router", ("router",)),
    ("app.modules.factoring.router", ("router",)),
    ("app.orchestrator.router", ("router",)),
]


def register_routes(app: FastAPI, prefix: str) -> None:
    for module_path, names in ROUTERS + OPTIONAL_ROUTERS:
        try:
            module = importlib.import_module(module_path)
        except ModuleNotFoundError as e:
            if (module_path, names) in OPTIONAL_ROUTERS and e.name == module_path:
                continue
            raise
        for name in names:
            app.include_router(getattr(module, name), prefix=prefix)


def import_all_models() -> None:
    """Import every models module so SQLAlchemy metadata is complete (Alembic, tests)."""
    for mod in ("platform_core", "notifications", "billing", "property", "community", "essential_services",
                "household", "concierge", "factoring"):
        try:
            importlib.import_module(f"app.modules.{mod}.models")
        except ModuleNotFoundError as e:
            if e.name != f"app.modules.{mod}.models":
                raise
    try:
        importlib.import_module("app.orchestrator.models")
    except ModuleNotFoundError as e:
        if e.name != "app.orchestrator.models":
            raise
