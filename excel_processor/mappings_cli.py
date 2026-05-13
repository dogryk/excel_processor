"""Mapping bundle CLI — install / list / remove.

Usage:
    python -m excel_processor.mappings install <bundle.zip>
    python -m excel_processor.mappings list
    python -m excel_processor.mappings remove <template_code>

Bundle format: a zip containing
    <template_code>_<template_version>.json   (one or more)
    models/<template_code>.json               (canonical, exactly one)

The install is atomic: if any JSON in the bundle fails schema validation, or
the canonical model is missing, nothing on disk changes.
"""

import argparse
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

from excel_processor.config import load_settings
from excel_processor.schemas import CanonicalModel, TemplateModel


def _validate_bundle_dir(extracted: Path) -> tuple[list[Path], list[Path], list[str]]:
    """Return (template_files, canonical_files, errors). Empty errors == valid."""
    errors: list[str] = []
    templates: list[Path] = []
    canonicals: list[Path] = []
    template_codes: set[str] = set()

    for path in sorted(extracted.glob("*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            tmpl = TemplateModel(**data)
        except Exception as exc:
            errors.append(f"{path.name}: schema invalid — {exc}")
            continue
        templates.append(path)
        template_codes.add(tmpl.template_code)

    models_dir = extracted / "models"
    if models_dir.exists():
        for path in sorted(models_dir.glob("*.json")):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                CanonicalModel(**data)
            except Exception as exc:
                errors.append(f"models/{path.name}: schema invalid — {exc}")
                continue
            canonicals.append(path)

    if not templates:
        errors.append("bundle has no template JSON files at top level")
    if not canonicals:
        errors.append("bundle has no canonical model under models/")

    canonical_codes = {p.stem for p in canonicals}
    missing = template_codes - canonical_codes
    if missing:
        errors.append(f"templates reference template_codes with no canonical: {sorted(missing)}")

    return templates, canonicals, errors


def install(bundle_zip: Path, mappings_dir: Path) -> int:
    if not bundle_zip.exists():
        print(f"error: bundle not found: {bundle_zip}", file=sys.stderr)
        return 2
    mappings_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as td:
        extracted = Path(td) / "extracted"
        extracted.mkdir()
        try:
            with zipfile.ZipFile(bundle_zip) as zf:
                # Defensive: reject path traversal entries.
                for name in zf.namelist():
                    if name.startswith("/") or ".." in Path(name).parts:
                        print(f"error: unsafe path in bundle: {name}", file=sys.stderr)
                        return 2
                zf.extractall(extracted)
        except zipfile.BadZipFile as exc:
            print(f"error: not a valid zip: {exc}", file=sys.stderr)
            return 2

        templates, canonicals, errors = _validate_bundle_dir(extracted)
        if errors:
            print("error: bundle validation failed:", file=sys.stderr)
            for e in errors:
                print(f"  - {e}", file=sys.stderr)
            return 1

        # ── Atomic-ish swap: copy into <mappings_dir>.new, then replace ──
        staging = mappings_dir.with_name(mappings_dir.name + ".new")
        if staging.exists():
            shutil.rmtree(staging)
        try:
            shutil.copytree(mappings_dir, staging) if mappings_dir.exists() else staging.mkdir(parents=True)
        except FileNotFoundError:
            staging.mkdir(parents=True)

        # Drop in the new files (overwrites same-named, leaves others alone).
        for path in templates:
            shutil.copy2(path, staging / path.name)
        models_target = staging / "models"
        models_target.mkdir(parents=True, exist_ok=True)
        for path in canonicals:
            shutil.copy2(path, models_target / path.name)

        backup = mappings_dir.with_name(mappings_dir.name + ".old")
        if backup.exists():
            shutil.rmtree(backup)
        if mappings_dir.exists():
            mappings_dir.rename(backup)
        staging.rename(mappings_dir)
        if backup.exists():
            shutil.rmtree(backup)

    template_codes = {Path(p).stem.split("_")[0] for p in templates}
    print(
        f"installed: bundle={bundle_zip.name} templates={len(templates)} "
        f"canonicals={len(canonicals)} template_codes={sorted(template_codes)}"
    )
    return 0


def list_installed(mappings_dir: Path) -> int:
    if not mappings_dir.exists():
        print(f"(empty: {mappings_dir} does not exist)")
        return 0
    templates = sorted(mappings_dir.glob("*.json"))
    canonicals = sorted((mappings_dir / "models").glob("*.json")) if (mappings_dir / "models").exists() else []
    print(f"mappings_dir: {mappings_dir}")
    print(f"templates ({len(templates)}):")
    for p in templates:
        print(f"  {p.name}")
    print(f"canonicals ({len(canonicals)}):")
    for p in canonicals:
        print(f"  models/{p.name}")
    return 0


def remove(template_code: str, mappings_dir: Path) -> int:
    if not mappings_dir.exists():
        print(f"error: mappings_dir does not exist: {mappings_dir}", file=sys.stderr)
        return 2
    removed = 0
    for p in list(mappings_dir.glob(f"{template_code}_*.json")):
        p.unlink()
        removed += 1
        print(f"removed: {p.name}")
    canonical = mappings_dir / "models" / f"{template_code}.json"
    if canonical.exists():
        canonical.unlink()
        removed += 1
        print(f"removed: models/{canonical.name}")
    if removed == 0:
        print(f"(nothing matched template_code={template_code})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="excel_processor.mappings")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_install = sub.add_parser("install", help="install a mapping bundle (.zip) atomically")
    p_install.add_argument("bundle", help="path to bundle .zip")
    p_install.add_argument("--mappings-dir", default=None, help="override mappings dir")

    p_list = sub.add_parser("list", help="list installed templates and canonicals")
    p_list.add_argument("--mappings-dir", default=None, help="override mappings dir")

    p_rm = sub.add_parser("remove", help="remove a template_code (and its canonical)")
    p_rm.add_argument("template_code")
    p_rm.add_argument("--mappings-dir", default=None, help="override mappings dir")

    args = parser.parse_args(argv)
    settings = load_settings(mappings_dir=args.mappings_dir)

    if args.cmd == "install":
        return install(Path(args.bundle), settings.mappings_dir)
    if args.cmd == "list":
        return list_installed(settings.mappings_dir)
    if args.cmd == "remove":
        return remove(args.template_code, settings.mappings_dir)
    return 2


if __name__ == "__main__":
    sys.exit(main())
