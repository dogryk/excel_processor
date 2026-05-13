"""Load mapping JSONs and canonical models from disk; reload on mtime change.

Layout (matches Stage 1 byte-for-byte):
    mappings/
      <template_code>_<template_version>.json   # one per template version
      models/
        <template_code>.json                     # canonical column set
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from excel_processor.excel_reader import read_version_cell
from excel_processor.logging_setup import get_logger
from excel_processor.schemas import CanonicalModel, TemplateModel

logger = get_logger()


@dataclass(frozen=True)
class MappingBundle:
    """Snapshot of all mappings loaded from disk."""

    templates: list[TemplateModel]
    canonicals: dict[str, CanonicalModel]  # template_code -> canonical
    mtime: float                            # max mtime across files; used for hot-reload

    def template_codes(self) -> list[str]:
        return sorted({t.template_code for t in self.templates})


def _walk_mtime(folder: Path) -> float:
    """Max mtime across every .json file under folder. Returns 0.0 if none."""
    if not folder.exists():
        return 0.0
    latest = 0.0
    for path in folder.rglob("*.json"):
        try:
            m = path.stat().st_mtime
            if m > latest:
                latest = m
        except OSError:
            continue
    return latest


def load_bundle(mappings_dir: Path) -> MappingBundle:
    """Read every *.json in mappings_dir and mappings_dir/models. Skip files
    that fail to parse — log and continue, so one bad file doesn't take down
    the whole batch.
    """
    templates: list[TemplateModel] = []
    canonicals: dict[str, CanonicalModel] = {}

    if not mappings_dir.exists():
        logger.error(f"mappings_dir does not exist: {mappings_dir}")
        return MappingBundle(templates=[], canonicals={}, mtime=0.0)

    for path in sorted(mappings_dir.glob("*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            templates.append(TemplateModel(**data))
        except Exception as exc:
            logger.warning(f"mapping_skip: path={path} reason={exc}")

    models_dir = mappings_dir / "models"
    if models_dir.exists():
        for path in sorted(models_dir.glob("*.json")):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                cm = CanonicalModel(**data)
                canonicals[cm.model_code] = cm
            except Exception as exc:
                logger.warning(f"canonical_skip: path={path} reason={exc}")

    return MappingBundle(
        templates=templates,
        canonicals=canonicals,
        mtime=_walk_mtime(mappings_dir),
    )


class MappingCache:
    """Caches a MappingBundle and reloads it lazily when mappings_dir mtime
    changes. Each ``run_batch`` tick should call ``get(...)`` once at start.
    """

    def __init__(self) -> None:
        self._bundle: Optional[MappingBundle] = None

    def get(self, mappings_dir: Path) -> MappingBundle:
        current = _walk_mtime(mappings_dir)
        if self._bundle is None or current > self._bundle.mtime:
            self._bundle = load_bundle(mappings_dir)
            logger.info(
                f"mappings_loaded: dir={mappings_dir} templates={len(self._bundle.templates)} "
                f"canonicals={len(self._bundle.canonicals)}"
            )
        return self._bundle


# Module-level cache so the same Airflow worker process reuses parsed templates
# across ticks — only reloads when files actually change on disk.
_cache = MappingCache()


def get_cached_bundle(mappings_dir: Path) -> MappingBundle:
    return _cache.get(mappings_dir)


def pick_template_for_file(
    file_path: Path,
    bundle: MappingBundle,
) -> tuple[Optional[TemplateModel], str]:
    """Return ``(template, reason)``. Reason is empty on success, else a short
    diagnostic suitable for an err_*.txt header.
    """
    candidates = [t for t in bundle.templates if t.version_cell.strip()]
    if not candidates:
        return None, "no templates with a version_cell are installed"

    attempts: list[str] = []
    for tmpl in candidates:
        expected = (tmpl.model_version.strip() or tmpl.template_version.strip())
        if not expected:
            continue
        actual = read_version_cell(str(file_path), tmpl.version_cell_sheet, tmpl.version_cell)
        attempts.append(
            f"{tmpl.template_code}/{tmpl.template_version} "
            f"@ {tmpl.version_cell_sheet or '<first>'}!{tmpl.version_cell}: "
            f"expected={expected!r} actual={actual!r}"
        )
        if actual is not None and actual == expected:
            return tmpl, ""

    return None, "version_cell did not match any installed mapping. Tried: " + " | ".join(attempts)
