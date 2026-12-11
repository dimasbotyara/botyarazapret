"""Запуск/остановка zapret: nfqws + файрвол. Порт run_zapret()/stop_zapret() из bash."""
from __future__ import annotations
import subprocess, time
from . import firewall
from .config import AppConfig
from .paths import PATHS
from .strategy import parse_bat_file, strategy_path

def stop_nfqws() -> None:
    subprocess.run(firewall.elevate_cmd() + ["pkill", "-f", "nfqws"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

class ZapretRunner:
    def __init__(self, config: AppConfig, paths=PATHS):
        self.cfg, self.paths = config, paths
        self.backend = None
    def start(self, strategy: str | None = None) -> None:
        cfg = self.cfg
        name = strategy or cfg.strategy
        path = strategy_path(name, self.paths) if name else None
        if path is None:
            raise RuntimeError(f"Стратегия '{name}' не найдена. Скачайте zapret-latest из главного меню.")
        if not self.paths.nfqws.is_file():
            raise RuntimeError("nfqws не скачан. Запустите приложение — оно само предложит скачать zapret-latest.")
        parsed = parse_bat_file(path, gamefilter_tcp=cfg.gamefiltertcp,
                                gamefilter_udp=cfg.gamefilterudp, repo_dir=self.paths.repo_dir)
        self.stop()
        time.sleep(0.3)
        self.backend = firewall.get_backend(cfg.firewall_backend)
        self.backend.setup(parsed.tcp_ports, parsed.udp_ports, cfg.interface)
        argv = [str(self.paths.nfqws), "--daemon", f"--dpi-desync-fwmark={firewall.NFT_MARK}",
                f"--qnum={firewall.NFT_QUEUE_NUM}"]
        for section in parsed.nfqws_params:
            argv += section
        r = firewall.run(argv)
        if r.returncode != 0:
            self.backend.clear()
            raise RuntimeError(f"nfqws не запустился: {r.stderr.strip()}")
    def stop(self) -> None:
        stop_nfqws()
        try:
            (self.backend or firewall.get_backend(self.cfg.firewall_backend)).clear()
        except RuntimeError:
            pass

# --- Режимы ipset: порт src/lib/ipswitch.sh ---------------------------------
from .constants import IPSET_ANY, IPSET_LOADED, IPSET_NONE  # noqa: E402

def ipset_mode(paths=PATHS) -> str:
    f = paths.repo_dir / "lists" / "ipset-all.txt"
    if not f.parent.is_dir():
        return "не поддерживается этой версией стратегий"
    f.touch(exist_ok=True)
    if "203.0.113.113/32" in f.read_text(errors="ignore"):
        return IPSET_NONE
    return IPSET_ANY if not f.read_text(errors="ignore").strip() else IPSET_LOADED

def cycle_ipset_mode(paths=PATHS) -> str:
    """Как в старом меню: Loaded -> None -> Any -> Loaded."""
    f = paths.repo_dir / "lists" / "ipset-all.txt"
    backup = f.with_suffix(".txt.backup")
    mode = ipset_mode(paths)
    if mode == IPSET_LOADED:
        if f.exists(): backup.write_bytes(f.read_bytes())
        f.write_text("203.0.113.113/32\n")
    elif mode == IPSET_NONE:
        f.write_text("")
    elif backup.exists():
        f.write_bytes(backup.read_bytes())
    return ipset_mode(paths)
