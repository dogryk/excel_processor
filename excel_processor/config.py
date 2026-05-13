"""Runtime configuration. Env vars first; settings.yaml as a fallback."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


_DEFAULT_YAML = Path(__file__).parent / "config" / "settings.yaml"


@dataclass(frozen=True)
class Settings:
    input_dir: Path
    output_dir: Path
    mappings_dir: Path
    ignore_recent_seconds: int
    log_level: str
    log_file: Path


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _coerce_int(v: Any, default: int) -> int:
    try:
        return int(v) if v is not None else default
    except (TypeError, ValueError):
        return default


def load_settings(
    input_dir: str | Path | None = None,
    output_dir: str | Path | None = None,
    mappings_dir: str | Path | None = None,
    ignore_recent_seconds: int | None = None,
    log_level: str | None = None,
    log_file: str | Path | None = None,
    settings_path: str | Path | None = None,
) -> Settings:
    """Resolve settings from explicit args > env vars > settings.yaml > defaults."""
    yaml_path = Path(settings_path) if settings_path else _DEFAULT_YAML
    y = _load_yaml(yaml_path)

    def pick(arg: Any, env_key: str, yaml_key: str, default: Any) -> Any:
        if arg is not None:
            return arg
        env = os.environ.get(env_key)
        if env:
            return env
        if yaml_key in y and y[yaml_key] is not None:
            return y[yaml_key]
        return default

    return Settings(
        input_dir=Path(pick(input_dir, "EX_INPUT_DIR", "input_dir", "/data/input_excel")),
        output_dir=Path(pick(output_dir, "EX_OUTPUT_DIR", "output_dir", "/data/output_csv")),
        mappings_dir=Path(pick(mappings_dir, "EX_MAPPINGS_DIR", "mappings_dir", "/opt/excel_processor/mappings")),
        ignore_recent_seconds=_coerce_int(
            pick(ignore_recent_seconds, "EX_IGNORE_RECENT_SECONDS", "ignore_recent_seconds", 5),
            5,
        ),
        log_level=str(pick(log_level, "EX_LOG_LEVEL", "log_level", "INFO")).upper(),
        log_file=Path(pick(log_file, "EX_LOG_FILE", "log_file", "logs/app.log")),
    )
