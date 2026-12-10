"""Loads config.yaml and secrets.yaml.

Where things live:
  DATA_DIR (env, default ./data; /data in Docker) holds the database, saved tiles,
  and on the NAS also your own config.yaml and secrets.yaml, so app updates never
  overwrite them. On first start the default config.yaml is copied there for you.
  Running from the project folder on a PC, config.yaml/secrets.yaml next to Home.py
  are used if DATA_DIR doesn't have its own copy."""
from __future__ import annotations

import os
from pathlib import Path

import yaml

import shutil

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DATA_DIR") or ROOT / "data")
DATA_DIR.mkdir(parents=True, exist_ok=True)

# First start in Docker: give the user an editable copy of the settings on the NAS share
if os.environ.get("DATA_DIR"):
    for name in ("config.yaml", "secrets.example.yaml"):
        if not (DATA_DIR / name).exists() and (ROOT / name).exists():
            shutil.copy(ROOT / name, DATA_DIR / name)


def _pick(name: str) -> Path:
    return DATA_DIR / name if (DATA_DIR / name).exists() else ROOT / name


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_config() -> dict:
    cfg = _read_yaml(_pick("config.yaml"))
    cfg["secrets"] = _read_yaml(_pick("secrets.yaml"))
    cfg.setdefault("commodities", {})
    cfg.setdefault("locations", [])
    cfg.setdefault("watchlist", [])
    cfg.setdefault("production", [])
    cfg.setdefault("notifications", {})
    # Quick override without editing the file:  GRAIN_PROVIDER=demo streamlit run Home.py
    if os.environ.get("GRAIN_PROVIDER"):
        cfg["data_provider"] = os.environ["GRAIN_PROVIDER"]
    return cfg


def secret(cfg: dict, *keys, default=""):
    node = cfg.get("secrets", {})
    for k in keys:
        if not isinstance(node, dict):
            return default
        node = node.get(k)
    return node if node not in (None, "") else default
