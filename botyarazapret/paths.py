"""Все пути приложения. Конфиги — только XDG ~/.config, данные — ~/.local/share."""
from __future__ import annotations
import os
from pathlib import Path

APP = "botyarazapret"
PROJECT_ROOT = Path(__file__).resolve().parent.parent

def _home(env: str, fallback: str) -> Path:
    return Path(os.environ.get(env) or Path.home() / fallback).expanduser()

class Paths:
    def __init__(self) -> None:
        self.config_dir = Path(os.environ.get("BOTYARAZAPRET_CONFIG_HOME") or _home("XDG_CONFIG_HOME", ".config") / APP)
        self.data_dir = Path(os.environ.get("BOTYARAZAPRET_DATA_HOME") or _home("XDG_DATA_HOME", ".local/share") / APP)
        self.config_file = self.config_dir / "config.json"
        self.repo_dir = self.data_dir / "zapret-latest"      # скачанные стратегии Flowseal
        self.nfqws = self.data_dir / "nfqws"
        self.pid_file = self.data_dir / "nfqws.pid"
        self.user_lists_dir = self.data_dir / "user-lists"
        self.results_dir = self.data_dir / "results"
        self.custom_strategies_dir = PROJECT_ROOT / "custom-strategies"

    def ensure(self) -> None:
        for d in (self.config_dir, self.data_dir, self.user_lists_dir, self.results_dir):
            d.mkdir(parents=True, exist_ok=True)

PATHS = Paths()
