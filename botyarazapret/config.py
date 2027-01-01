"""Конфигурация и пресеты: ~/.config/botyarazapret/config.json (никогда в репозитории)."""
from __future__ import annotations

import json
import math
import os
import stat
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .paths import PATHS

# Каталог сервисов для чекбоксов в TUI. Домены проверяются параллельно.
SERVICES: dict[str, dict] = {
    "youtube": {"title": "YouTube", "domains": ["www.youtube.com", "redirector.googlevideo.com", "i.ytimg.com", "www.google.com"]},
    "discord": {"title": "Discord", "domains": ["discord.com", "gateway.discord.gg", "cdn.discordapp.com", "discord.media"]},
    "telegram": {"title": "Telegram", "domains": ["web.telegram.org", "telegram.org"]},
    "twitch": {"title": "Twitch", "domains": ["www.twitch.tv", "static.twitchcdn.net"]},
    "github": {"title": "GitHub", "domains": ["github.com", "raw.githubusercontent.com"]},
    "instagram": {"title": "Instagram", "domains": ["www.instagram.com", "static.cdninstagram.com"]},
}


def builtin_presets() -> list[dict]:
    return [
        {"name": "YouTube", "services": ["youtube"], "domains": [], "check_quic": False},
        {"name": "Discord", "services": ["discord"], "domains": [], "check_quic": False},
        {"name": "YouTube + Discord", "services": ["youtube", "discord"], "domains": [], "check_quic": True},
        {"name": "Все сервисы", "services": list(SERVICES), "domains": [], "check_quic": False},
        {"name": "Только свои домены", "services": [], "domains": [], "check_quic": False},
    ]


def _string_list(value) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [item for item in value if isinstance(item, str)]


@dataclass
class AppConfig:
    strategy: str = ""
    interface: str = "any"
    gamefiltertcp: bool = False
    gamefilterudp: bool = False
    firewall_backend: str = "auto"          # auto | nftables | iptables
    zapret_version: str = "latest"          # при первом запуске скачивается zapret-latest
    strategies_rev: str = ""                # пусто = закреплённый проверенный коммит
    concurrency: int = 16                   # параллельных проверок доменов (asyncio)
    timeout: float = 5.0
    settle_seconds: float = 1.5             # пауза после запуска стратегии перед проверкой
    custom_domains: list[str] = field(default_factory=list)   # свои домены, сохраняются
    selected_services: list[str] = field(default_factory=lambda: ["youtube", "discord"])
    presets: list[dict] = field(default_factory=builtin_presets)

    def __post_init__(self) -> None:
        # A hand-edited/old config must not crash the whole application.  Keep
        # valid values and replace only values with unusable types/ranges.
        defaults = {"strategy": "", "interface": "any", "zapret_version": "latest", "strategies_rev": ""}
        for name, default in defaults.items():
            if not isinstance(getattr(self, name), str):
                setattr(self, name, default)
        if not self.interface:
            self.interface = "any"
        if not self.zapret_version:
            self.zapret_version = "latest"
        if self.firewall_backend not in ("auto", "nftables", "iptables"):
            self.firewall_backend = "auto"
        self.gamefiltertcp = self.gamefiltertcp if isinstance(self.gamefiltertcp, bool) else False
        self.gamefilterudp = self.gamefilterudp if isinstance(self.gamefilterudp, bool) else False
        try:
            if isinstance(self.concurrency, bool):
                raise ValueError
            self.concurrency = max(1, min(64, int(self.concurrency)))
        except (TypeError, ValueError, OverflowError):
            self.concurrency = 16
        for name, default in (("timeout", 5.0), ("settle_seconds", 1.5)):
            try:
                value = float(getattr(self, name))
                if not math.isfinite(value) or value <= 0:
                    raise ValueError
                setattr(self, name, value)
            except (TypeError, ValueError, OverflowError):
                setattr(self, name, default)
        raw_custom_domains = getattr(self, "custom_domains", [])
        self.custom_domains = []
        for domain in _string_list(raw_custom_domains):
            normalized = normalize_domain(domain)
            if normalized and normalized not in self.custom_domains:
                self.custom_domains.append(normalized)
        self.selected_services = list(dict.fromkeys(
            key for key in _string_list(getattr(self, "selected_services", [])) if key in SERVICES
        ))
        raw_presets = getattr(self, "presets", [])
        if not isinstance(raw_presets, list) or not raw_presets:
            self.presets = builtin_presets()
            return
        presets = []
        for preset in raw_presets:
            if not isinstance(preset, dict) or not isinstance(preset.get("name"), str) or not preset["name"]:
                continue
            presets.append({
                "name": preset["name"],
                "services": [key for key in _string_list(preset.get("services", [])) if key in SERVICES],
                "domains": _string_list(preset.get("domains", [])),
                "check_quic": preset.get("check_quic") if isinstance(preset.get("check_quic"), bool) else False,
            })
        self.presets = presets or builtin_presets()

    @classmethod
    def load(cls, path=None) -> "AppConfig":
        path = Path(path) if path is not None else PATHS.config_file
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        known = cls.__dataclass_fields__
        try:
            return cls(**{k: v for k, v in raw.items() if k in known})
        except (TypeError, ValueError):
            return cls()

    def save(self, path=None) -> None:
        path = Path(path) if path is not None else PATHS.config_file
        path.parent.mkdir(parents=True, exist_ok=True)
        # mkstemp in the same directory makes replacement atomic and avoids
        # collisions between concurrent invocations (and config.json.tmp
        # accidentally replacing a different config file).
        try:
            previous_stat = path.stat()
        except OSError:
            previous_stat = None
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(asdict(self), stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            os.chmod(tmp_name, stat.S_IMODE(previous_stat.st_mode) if previous_stat else 0o644)
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                # `sudo ... config set` must not leave the user's config
                # root-owned and unreadable.  For an existing file preserve
                # its owner; for a new one use the config directory's owner.
                owner = previous_stat
                if owner is None:
                    try:
                        owner = path.parent.stat()
                    except OSError:
                        owner = None
                if owner is not None:
                    try:
                        os.chown(tmp_name, owner.st_uid, owner.st_gid)
                    except PermissionError:
                        pass
            os.replace(tmp_name, path)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    def domains_for(self, services=None, extra=None) -> list[str]:
        """Домены выбранных сервисов + свои, без дублей, с сохранением порядка."""
        out: list[str] = []
        if services is None:
            selected = self.selected_services
        elif isinstance(services, str):
            selected = [services]
        else:
            selected = services or []
        for key in selected:
            for domain in SERVICES.get(key, {}).get("domains", []):
                normalized = normalize_domain(domain)
                if normalized and normalized not in out:
                    out.append(normalized)
        custom = self.custom_domains if extra is None else extra
        for domain in _string_list(custom):
            normalized = normalize_domain(domain)
            if normalized and normalized not in out:
                out.append(normalized)
        return out

    def domains_for_preset(self, preset: dict | None) -> list[str]:
        """Resolve a preset without leaking the current custom-domain selection.

        An empty services+domains preset is the built-in "only custom domains"
        preset and therefore uses the current custom list.  A preset with
        services but an empty domains list deliberately checks only services.
        """
        if not preset:
            return self.domains_for()
        services = _string_list(preset.get("services", []))
        domains = _string_list(preset.get("domains", []))
        if not services and not domains:
            domains = self.custom_domains
        return self.domains_for(services, extra=domains)


def normalize_domain(value: str) -> str:
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if not value:
        return ""
    if value.lower().startswith(("http://", "https://")):
        # Host names are case-insensitive, but URL paths are not.  Preserve
        # path/query case while normalizing scheme and host.
        try:
            parts = urlsplit(value)
            if not parts.hostname or parts.username is not None or parts.password is not None:
                return value
            host = parts.hostname.lower()
            if ":" in host:
                host = f"[{host}]"
            if parts.port is not None:
                host += f":{parts.port}"
            return urlunsplit((parts.scheme.lower(), host, parts.path, parts.query, parts.fragment))
        except ValueError:
            return value
    host = value.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if host.startswith("[") and "]" in host:
        # Keep brackets and an optional port so the checker can validate it.
        return host.lower()
    if host.count(":") == 1:
        name, port = host.rsplit(":", 1)
        if port.isdigit():
            host = name
    return host.lower()
