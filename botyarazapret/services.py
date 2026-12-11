"""Системный сервис, ярлык и sudoers — порты init-backends/*.sh, desktop.sh, permissions.sh."""
from __future__ import annotations
import os, shutil, subprocess
from pathlib import Path
from . import firewall
from .constants import SERVICE_NAME
from .paths import PATHS, PROJECT_ROOT

ENTRY = ["/usr/bin/env", "python3", str(PROJECT_ROOT / "zapret.py")]

def detect_init() -> str:
    if Path("/run/systemd/system").exists(): return "systemd"
    if shutil.which("rc-service"): return "openrc"
    if shutil.which("dinitctl"): return "dinit"
    if Path("/etc/s6").exists() or shutil.which("s6-svscan"): return "s6"
    if shutil.which("sv") and Path("/etc/runit").exists(): return "runit"
    return "systemd"

def _write(path: str, content: str, mode=0o644) -> None:
    tmp = Path(f"/tmp/{SERVICE_NAME}.tmp"); tmp.write_text(content)
    firewall.run(["install", "-m", oct(mode)[2:], str(tmp), path], check=True)

def install_service() -> str:
    init, cmd = detect_init(), " ".join(ENTRY)
    if init == "systemd":
        _write(f"/etc/systemd/system/{SERVICE_NAME}.service",
               f"[Unit]\nDescription=Zapret Discord YouTube (nfqws)\nAfter=network-online.target\nWants=network-online.target\n\n"
               f"[Service]\nType=simple\nUser=root\nExecStart={cmd} daemon\nExecStop={cmd} kill\n\n[Install]\nWantedBy=multi-user.target\n")
        firewall.run(["systemctl", "daemon-reload"], check=True)
        firewall.run(["systemctl", "enable", "--now", SERVICE_NAME], check=True)
    elif init == "openrc":
        _write(f"/etc/init.d/{SERVICE_NAME}",
               f'#!/sbin/openrc-run\ndescription="Zapret Discord YouTube"\ncommand="/usr/bin/env"\ncommand_args="python3 {ENTRY[2]} daemon"\ncommand_background="yes"\npidfile="/run/{SERVICE_NAME}.pid"\ndepend() {{ need net; after firewall; }}\n', 0o755)
        firewall.run(["rc-update", "add", SERVICE_NAME, "default"])
        firewall.run(["rc-service", SERVICE_NAME, "start"])
    elif init in ("runit", "s6", "dinit"):
        svc_dir = {"runit": f"/etc/sv/{SERVICE_NAME}", "s6": f"/etc/s6/sv/{SERVICE_NAME}", "dinit": f"/etc/dinit.d"}[init]
        if init == "dinit":
            _write(f"/etc/dinit.d/{SERVICE_NAME}", f"type = process\ncommand = {cmd} daemon\ndepends-on = network\n")
            firewall.run(["dinitctl", "start", SERVICE_NAME])
        else:
            firewall.run(["mkdir", "-p", svc_dir], check=True)
            _write(f"{svc_dir}/run", f"#!/bin/sh\nexec {cmd} daemon\n", 0o755)
            if init == "runit":
                firewall.run(["ln", "-sfn", svc_dir, f"/var/service/{SERVICE_NAME}"])
    else:
        raise RuntimeError(f"Неизвестная init-система: {init}")
    return init

def service_action(action: str) -> subprocess.CompletedProcess:
    init = detect_init()
    table = {"systemd": ["systemctl", action, SERVICE_NAME],
             "openrc": ["rc-service", SERVICE_NAME, action],
             "dinit": ["dinitctl", action, SERVICE_NAME],
             "runit": ["sv", action, SERVICE_NAME],
             "s6": ["s6-svc", {"start": "-u", "stop": "-d", "restart": "-t"}.get(action, "-u"), f"/var/service/{SERVICE_NAME}"]}
    if action == "remove":
        return remove_service()
    return firewall.run(table[init])

def remove_service() -> subprocess.CompletedProcess:
    service_action("stop")
    init = detect_init()
    files = {"systemd": f"/etc/systemd/system/{SERVICE_NAME}.service",
             "openrc": f"/etc/init.d/{SERVICE_NAME}", "dinit": f"/etc/dinit.d/{SERVICE_NAME}"}.get(init)
    if files:
        firewall.run(["rm", "-f", files])
    if init == "systemd":
        firewall.run(["systemctl", "disable", SERVICE_NAME]); firewall.run(["systemctl", "daemon-reload"])
    return subprocess.CompletedProcess([], 0)

def service_status() -> str:
    init = detect_init()
    cmd = {"systemd": ["systemctl", "is-active", SERVICE_NAME], "openrc": ["rc-service", SERVICE_NAME, "status"],
           "runit": ["sv", "status", SERVICE_NAME]}.get(init)
    if not cmd: return "статус недоступен для этой init-системы"
    r = subprocess.run(cmd, capture_output=True, text=True)
    return (r.stdout or r.stderr).strip() or "неизвестно"

def desktop_install(paths=PATHS) -> Path:
    target = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "applications" / "zapret-discord-youtube.desktop"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("[Desktop Entry]\nVersion=1.0\nType=Application\nName=Zapret Discord YouTube\n"
                      "Comment=Обход замедления YouTube и Discord\n"
                      f"Exec=/usr/bin/env python3 {PROJECT_ROOT / 'zapret.py'}\n"
                      "Icon=network-workgroup\nTerminal=true\nCategories=Network;System;\nKeywords=zapret;youtube;discord;dpi;\n")
    return target

def setup_permissions() -> Path:
    """sudoers: nfqws/nft/iptables без пароля (как старый setup-permissions)."""
    user = os.environ.get("SUDO_USER") or os.environ.get("USER", "")
    cmds = [p for p in (shutil.which("nft"), shutil.which("iptables"), shutil.which("ip6tables"), str(PATHS.nfqws)) if p]
    path = f"/etc/sudoers.d/{SERVICE_NAME}"
    _write(path, "".join(f"{user} ALL=(root) NOPASSWD: {c}\n" for c in cmds), 0o440)
    return Path(path)
