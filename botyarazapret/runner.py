"""Запуск/остановка zapret: nfqws + файрвол. Порт run_zapret()/stop_zapret() из bash."""
from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path

from . import firewall
from .config import AppConfig
from .paths import PATHS
from .strategy import parse_bat_file, strategy_path


def _pid_from_file(pid_file: Path) -> int | None:
    try:
        pid = int(pid_file.read_text(encoding="ascii").strip())
        return pid if pid > 0 else None
    except (OSError, ValueError):
        return None


def _is_nfqws_pid(pid: int) -> bool:
    """Avoid signalling an unrelated process if a stale pidfile was reused."""
    try:
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    if not argv or not argv[0]:
        return False
    return Path(os.fsdecode(argv[0])).name == "nfqws"


def _signal_pid(pid: int) -> None:
    if os.geteuid() == 0:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        return
    # nfqws may have been started through sudo/doas.  Use the same elevation
    # mechanism as the rest of the application instead of signalling a
    # process belonging to another user.
    firewall.run(["kill", str(pid)], check=True)


def stop_nfqws(pid_file=None, nfqws=None) -> None:
    """Stop only the instance owned by this application when a pidfile exists.

    The fallback for processes started by older versions uses `pkill -x`, not
    `pkill -f`: the latter also matches unrelated commands containing nfqws in
    their arguments.
    """
    signaled = False
    if pid_file is not None:
        path = Path(pid_file)
        pid = _pid_from_file(path)
        if pid is not None and _is_nfqws_pid(pid):
            try:
                _signal_pid(pid)
                signaled = True
            except (OSError, RuntimeError, subprocess.SubprocessError):
                # Keep stop best-effort, as the old script did.  The firewall
                # is still cleaned by ZapretRunner.stop().
                pass
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        if signaled:
            return
    # No usable pidfile (first run or an older installation): fall back to an
    # exact process-name match, never a broad command-line substring match.
    try:
        subprocess.run(firewall.elevate_cmd() + ["pkill", "-x", "nfqws"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        pass


class ZapretRunner:
    def __init__(self, config: AppConfig, paths=PATHS):
        self.cfg, self.paths = config, paths
        self.backend = None
        default_pid_file = getattr(paths, "data_dir", Path.home() / ".local/share/botyarazapret") / "nfqws.pid"
        self.pid_file = Path(getattr(paths, "pid_file", default_pid_file))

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
        try:
            self.backend = firewall.get_backend(cfg.firewall_backend)
            self.paths.nfqws.parent.mkdir(parents=True, exist_ok=True)
            self.pid_file.parent.mkdir(parents=True, exist_ok=True)
            self.backend.setup(parsed.tcp_ports, parsed.udp_ports, cfg.interface)
            argv = [str(self.paths.nfqws), "--daemon", f"--dpi-desync-fwmark={firewall.NFT_MARK}",
                    f"--qnum={firewall.NFT_QUEUE_NUM}", f"--pidfile={self.pid_file}"]
            for section in parsed.nfqws_params:
                argv += section
            result = firewall.run(argv)
            if result.returncode != 0:
                raise RuntimeError(f"nfqws не запустился: {result.stderr.strip()}")
        except Exception:
            if self.backend is not None:
                try:
                    self.backend.clear()
                except Exception:
                    pass
            try:
                self.pid_file.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def is_running(self) -> bool:
        pid = _pid_from_file(self.pid_file)
        return pid is not None and _is_nfqws_pid(pid)

    def stop(self) -> None:
        stop_nfqws(self.pid_file, self.paths.nfqws)
        try:
            (self.backend or firewall.get_backend(self.cfg.firewall_backend)).clear()
        except (RuntimeError, OSError, subprocess.SubprocessError):
            pass


# --- Режимы ipset: порт src/lib/ipswitch.sh ---------------------------------
from .constants import IPSET_ANY, IPSET_LOADED, IPSET_NONE  # noqa: E402


def ipset_mode(paths=PATHS) -> str:
    f = paths.repo_dir / "lists" / "ipset-all.txt"
    if not f.parent.is_dir():
        return "не поддерживается этой версией стратегий"
    f.touch(exist_ok=True)
    content = f.read_text(errors="ignore")
    if content.strip() == "203.0.113.113/32":
        return IPSET_NONE
    return IPSET_ANY if not content.strip() else IPSET_LOADED


def cycle_ipset_mode(paths=PATHS) -> str:
    """Как в старом меню: Loaded -> None -> Any -> Loaded."""
    f = paths.repo_dir / "lists" / "ipset-all.txt"
    backup = f.with_suffix(".txt.backup")
    mode = ipset_mode(paths)
    if mode == IPSET_LOADED:
        if f.exists():
            backup.write_bytes(f.read_bytes())
        f.write_text("203.0.113.113/32\n")
    elif mode == IPSET_NONE:
        f.write_text("")
    elif mode == IPSET_ANY:
        if not backup.exists():
            raise RuntimeError("Нет резервной копии ipset-all.txt; загрузите список заново")
        f.write_bytes(backup.read_bytes())
    return ipset_mode(paths)
