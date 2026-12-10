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


def _fill_defaults(user: dict, defaults: dict) -> dict:
    """Add settings that new versions bring (new commodities, CFTC codes, ...) to the
    user's own config.yaml without changing anything already set there."""
    for k, v in defaults.items():
        if k not in user:
            user[k] = v
        elif isinstance(user[k], dict) and isinstance(v, dict):
            _fill_defaults(user[k], v)
    return user


def load_config() -> dict:
    cfg = _read_yaml(_pick("config.yaml"))
    if _pick("config.yaml") != ROOT / "config.yaml":
        cfg = _fill_defaults(cfg, _read_yaml(ROOT / "config.yaml"))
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


# ---------------------------------------------------------------- saving (Settings page)
def _dump(path: Path, data: dict, header: str):
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(header)
        yaml.safe_dump(data, f, sort_keys=False, allow_unicode=True, default_flow_style=False)
    tmp.replace(path)


def save_config(cfg: dict):
    """Write settings to DATA_DIR/config.yaml (secrets are kept separately)."""
    data = {k: v for k, v in cfg.items() if k != "secrets"}
    _dump(DATA_DIR / "config.yaml", data,
          "# Grain Dashboard settings. Edited from the Settings page; you can also edit by hand.\n")


def save_secrets(sec: dict):
    _dump(DATA_DIR / "secrets.yaml", sec,
          "# Keys and passwords for the Grain Dashboard. Never share this file.\n")
    try:
        os.chmod(DATA_DIR / "secrets.yaml", 0o600)
    except OSError:
        pass
