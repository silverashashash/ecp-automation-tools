from __future__ import annotations

import importlib.util
import json
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI

logger = logging.getLogger("local_hub.bundle")


@dataclass(frozen=True)
class LoadedModuleInfo:
    name: str
    file: str
    prefix: str
    description: str


@dataclass(frozen=True)
class BundleContext:
    bundle_dir: Path
    web_dist_dir: Path
    modules_dir: Path
    manifest: dict[str, Any]
    loaded_modules: tuple[LoadedModuleInfo, ...]


def resolve_bundle_dir(project_root: Path) -> Path:
    """Resolve external hot-swappable app_bundle directory.

    Priority:
    1. ECP_APP_BUNDLE_DIR environment variable
    2. Sibling `app_bundle/` next to PyInstaller executable (when frozen)
    3. `app_bundle/` under repository root
    """
    env_dir = os.environ.get("ECP_APP_BUNDLE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return (Path(sys.executable).resolve().parent / "app_bundle").resolve()
    return (project_root / "app_bundle").resolve()


def load_manifest(bundle_dir: Path) -> dict[str, Any]:
    manifest_path = bundle_dir / "manifest.json"
    if not manifest_path.is_file():
        return {
            "bundle_version": "0.0.0-uninitialized",
            "architecture": "local-hub-with-hot-bundle",
            "tools": [],
        }
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"tools": []}
    except Exception as exc:
        logger.warning("Failed to parse manifest.json: %s", exc)
        return {"bundle_version": "error", "error": str(exc), "tools": []}


def load_bundle_modules(app: FastAPI, bundle_dir: Path) -> BundleContext:
    """Dynamically load Python business routers from app_bundle/modules/*.py."""
    modules_dir = bundle_dir / "modules"
    web_dist_dir = bundle_dir / "web_dist"
    manifest = load_manifest(bundle_dir)
    loaded: list[LoadedModuleInfo] = []

    if modules_dir.is_dir():
        bundle_str = str(bundle_dir)
        if bundle_str not in sys.path:
            sys.path.insert(0, bundle_str)
        for py_file in sorted(modules_dir.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            module_name = f"ecp_bundle_mod_{py_file.stem}"
            try:
                spec = importlib.util.spec_from_file_location(module_name, py_file)
                if spec is None or spec.loader is None:
                    continue
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                router = getattr(mod, "router", None)
                if isinstance(router, APIRouter):
                    app.include_router(router)
                    meta = getattr(mod, "MODULE_META", {}) or {}
                    loaded.append(
                        LoadedModuleInfo(
                            name=str(meta.get("name", py_file.stem)),
                            file=py_file.name,
                            prefix=str(getattr(router, "prefix", "")),
                            description=str(meta.get("description", "")),
                        )
                    )
                    logger.info("Loaded hot-bundle module: %s (%s)", py_file.name, getattr(router, "prefix", ""))
            except Exception as exc:
                logger.exception("Failed to load bundle module %s: %s", py_file.name, exc)

    return BundleContext(
        bundle_dir=bundle_dir,
        web_dist_dir=web_dist_dir,
        modules_dir=modules_dir,
        manifest=manifest,
        loaded_modules=tuple(loaded),
    )
