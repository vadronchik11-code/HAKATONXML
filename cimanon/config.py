from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DICT_DIR = Path(__file__).resolve().parent.parent / "dictionaries"

DEFAULTS: dict[str, Any] = {
    "seed": None,
    "language": "ru",
    "dictionary_dir": None,
    "dictionary_overrides": {},
    "coordinates": "shift",
    "attachments": "anonymize",
    "external_urls": "anonymize",
    "safe_url_hosts": [],
    "keep_words": [],
    "keep_name_classes": None,
    "inn_keep_region_digits": 0,
    "scan_unknown_fields": True,
    "comments": "anonymize",
}

class ConfigError(Exception):
    pass

def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"Не удалось прочитать {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: ожидается JSON-объект")
    return data

def load_config(path: Path | None, seed: str | None = None, language: str | None = None) -> dict:
    cfg = dict(DEFAULTS)
    if path:
        loaded = _read_json(path)
        unknown = sorted(set(loaded) - set(DEFAULTS))
        if unknown:
            import sys
            print("Предупреждение: в конфигурации есть неизвестные ключи (игнорируются): "
                  + ", ".join(unknown) + ". Словари задаются в dictionaries/<язык>.json "
                  "или через dictionary_overrides.", file=sys.stderr)
        cfg.update(loaded)
    if seed is not None:
        cfg["seed"] = seed
    if language is not None:
        cfg["language"] = language
    if not isinstance(cfg.get("seed"), str) or not cfg["seed"].strip():
        raise ConfigError("Укажите seed: --seed или поле \"seed\" в конфигурации.")
    if cfg["coordinates"] not in ("shift", "keep", "zero"):
        raise ConfigError("coordinates: shift | keep | zero")
    cfg["dictionary"] = load_dictionary(cfg["language"], cfg.get("dictionary_dir"), cfg.get("dictionary_overrides"))
    return cfg

def load_dictionary(language: str, extra_dir: str | None = None, overrides: dict | None = None) -> dict:
    base = _read_json(DICT_DIR / "ru.json")
    if language != "ru":
        candidates = [Path(extra_dir) / f"{language}.json"] if extra_dir else []
        candidates.append(DICT_DIR / f"{language}.json")
        for cand in candidates:
            if cand.is_file():
                base.update(_read_json(cand))
                break
        else:
            raise ConfigError(f"Словарь для языка '{language}' не найден (dictionaries/{language}.json)")
    elif extra_dir and (Path(extra_dir) / "ru.json").is_file():
        base.update(_read_json(Path(extra_dir) / "ru.json"))
    if overrides:
        base.update(overrides)
    for key in ("fruits", "male_names", "female_names"):
        if not isinstance(base.get(key), list) or len(base[key]) < 3:
            raise ConfigError(f"Словарь: '{key}' должен содержать минимум 3 значения")
    return base
