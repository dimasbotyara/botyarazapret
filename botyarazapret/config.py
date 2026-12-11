"""Конфигурация и пресеты: ~/.config/botyarazapret/config.json (никогда не в репозитории)."""
from __future__ import annotations
import json
from dataclasses import asdict, dataclass, field
from .paths import PATHS

# Каталог сервисов для чекбоксов в TUI. Домены проверяются параллельно.
SERVICES: dict[str, dict] = {
    "youtube":  {"title": "YouTube",  "domains": ["www.youtube.com", "redirector.googlevideo.com", "i.ytimg.com", "www.google.com"]},
    "discord":  {"title": "Discord",  "domains": ["discord.com", "gateway.discord.gg", "cdn.discordapp.com", "discord.media"]},
    "telegram": {"title": "Telegram", "domains": ["web.telegram.org", "telegram.org"]},
    "twitch":   {"title": "Twitch",   "domains": ["www.twitch.tv", "static.twitchcdn.net"]},
    "github":   {"title": "GitHub",   "domains": ["github.com", "raw.githubusercontent.com"]},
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

    @classmethod
    def load(cls, path=None) -> "AppConfig":
        path = path or PATHS.config_file
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        known = cls.__dataclass_fields__
        cfg = cls(**{k: v for k, v in raw.items() if k in known})
        if not cfg.presets:
            cfg.presets = builtin_presets()
        return cfg

    def save(self, path=None) -> None:
        path = path or PATHS.config_file
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)  # атомарная запись

    def domains_for(self, services=None, extra=None) -> list[str]:
        """Домены выбранных сервисов + свои, без дублей, с сохранением порядка."""
        out: list[str] = []
        for key in (self.selected_services if services is None else services):
            for d in SERVICES.get(key, {}).get("domains", []):
                if d not in out:
                    out.append(d)
        for d in (self.custom_domains if extra is None else extra):
            d = normalize_domain(d)
            if d and d not in out:
                out.append(d)
        return out

def normalize_domain(value: str) -> str:
    d = value.strip().lower()
    for prefix in ("https://", "http://"):
        if d.startswith(prefix):
            return d  # полный URL оставляем как есть (удобно для локальных тестов)
    return d.split("/")[0].split(":")[0]
