"""Системный сервис, ярлык и sudoers — порты init-backends/*.sh, desktop.sh, permissions.sh."""
from __future__ import annotations
import os, shutil, subprocess
from pathlib import Path
from . import firewall
from .constants import SERVICE_NAME
from .paths import PATHS, PROJECT_ROOT

ENTRY = ["/usr/bin/env", "python3", str(PROJECT_ROOT / "zapret.py")]

def detect_init() -> str:
    """Порт init.sh: смотрим PID 1 (/proc/1/comm и exe), а не только наличие утилит."""
    comm, exe = "", ""
    try:
        comm = Path("/proc/1/comm").read_text().strip()
        exe = Path("/proc/1/exe").resolve().name
    except OSError:
        pass
    if exe == "systemd" or Path("/run/systemd/system").exists(): return "systemd"
    if exe == "dinit" or comm == "dinit": return "dinit"
    if exe.startswith("runit"): return "runit"
    if exe.startswith("s6-svscan") or Path("/run/s6").exists(): return "s6"
    if Path("/run/openrc").exists() or shutil.which("rc-service"): return "openrc"
    if exe == "init" or comm == "init": return "sysvinit"
    # Фолбэк для контейнеров/CI, где PID 1 — не init
    for name, probe in (("openrc", "rc-service"), ("dinit", "dinitctl"), ("runit", "sv"), ("s6", "s6-svscan")):
        if shutil.which(probe): return name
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
        _write(f"/etc/logrotate.d/{SERVICE_NAME}",
               f"/var/log/{SERVICE_NAME}.log {{\n daily\n rotate 7\n compress\n missingok\n notifempty\n copytruncate\n}}\n")
        firewall.run(["rc-update", "add", SERVICE_NAME, "default"])
        firewall.run(["rc-service", SERVICE_NAME, "start"])
    elif init in ("runit", "s6", "dinit"):
        svc_dir = {"runit": f"/etc/sv/{SERVICE_NAME}", "s6": f"/etc/s6/sv/{SERVICE_NAME}", "dinit": f"/etc/dinit.d"}[init]
        if init == "dinit":
            _write(f"/etc/dinit.d/{SERVICE_NAME}",
                   f"type = process\ncommand = {cmd} daemon\nstop-command = {cmd} kill\nwaits-for = network.target\nrestart = on-failure\nrestart-delay = 1\nrestart-limit-count = 5\n")
            firewall.run(["dinitctl", "start", SERVICE_NAME])
        else:
            firewall.run(["mkdir", "-p", svc_dir], check=True)
            _write(f"{svc_dir}/run", f"#!/bin/sh\nexec 2>&1\nexec {cmd} daemon\n", 0o755)
            _write(f"{svc_dir}/finish", f"#!/bin/sh\nexec {cmd} kill\n", 0o755)
            if init == "runit":
                firewall.run(["mkdir", "-p", "/var/service"], check=True)
                firewall.run(["ln", "-sfn", svc_dir, f"/var/service/{SERVICE_NAME}"])
            if init == "s6":
                firewall.run(["mkdir", "-p", f"{svc_dir}/log", f"/var/log/{SERVICE_NAME}"], check=True)
                _write(f"{svc_dir}/log/run", f"#!/bin/sh\nexec s6-log n20 s1000000 /var/log/{SERVICE_NAME}\n", 0o755)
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
    if init == "openrc":
        firewall.run(["rc-update", "del", SERVICE_NAME, "default"]); firewall.run(["rm", "-f", f"/etc/logrotate.d/{SERVICE_NAME}"])
    if init == "dinit":
        firewall.run(["dinitctl", "disable", SERVICE_NAME]); firewall.run(["dinitctl", "unload", SERVICE_NAME])
    if init in ("runit", "s6"):
        firewall.run(["rm", "-rf", f"/etc/sv/{SERVICE_NAME}" if init == "runit" else f"/etc/s6/sv/{SERVICE_NAME}",
                      f"/var/service/{SERVICE_NAME}"])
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

SUDOERS_FILE = "/etc/sudoers.d/botyarazapret"
LEGACY_SUDOERS_FILE = "/etc/sudoers.d/zapret"  # имя из оригинального bash-порта, чистим при настройке
DOAS_CONF = "/etc/doas.conf"

def _cmd(name: str) -> str:
    return shutil.which(name) or f"/usr/bin/{name}"

def permissions_rules(user: str) -> tuple[list[str], list[str]]:
    """(sudoers-строки, doas-строки) — порт generate_sudoers_content/generate_doas_rules."""
    cmds = [_cmd("nft"), _cmd("iptables"), _cmd("ip6tables"), str(PATHS.nfqws)]
    sudoers = [f"{user} ALL=(root) NOPASSWD: {c} *" for c in cmds]
    sudoers.append(f"{user} ALL=(root) NOPASSWD: {_cmd('pkill')} -f nfqws")
    doas = [f"permit nopass {user} as root cmd {c}" for c in cmds]
    doas.append(f"permit nopass {user} as root cmd {_cmd('pkill')} args -f nfqws")
    return sudoers, doas

def setup_permissions(user: str = "") -> Path:
    """sudoers при sudo, правила в doas.conf при doas — как старый setup_permissions."""
    user = user or os.environ.get("SUDO_USER") or os.environ.get("USER", "")
    _, doas_rules = permissions_rules(user)
    if shutil.which("doas") and not shutil.which("sudo"):
        existing = Path(DOAS_CONF).read_text() if Path(DOAS_CONF).exists() else ""
        block = "# Zapret Discord YouTube - nopass\n" + "\n".join(doas_rules) + "\n"
        tmp = Path(f"/tmp/{SERVICE_NAME}-doas.tmp"); tmp.write_text(existing + "\n" + block)
        firewall.run(["install", "-m", "644", str(tmp), DOAS_CONF], check=True)
        return Path(DOAS_CONF)
    sudoers, _ = permissions_rules(user)
    if Path(LEGACY_SUDOERS_FILE).exists():
        firewall.run(["rm", "-f", LEGACY_SUDOERS_FILE])
    _write(SUDOERS_FILE, "# Zapret Discord YouTube\n" + "\n".join(sudoers) + "\n", 0o440)
    if shutil.which("visudo"):  # как раньше: битый синтаксис — удаляем файл
        if firewall.run(["visudo", "-c", "-f", SUDOERS_FILE]).returncode != 0:
            firewall.run(["rm", "-f", SUDOERS_FILE]); raise RuntimeError("visudo отклонил sudoers, файл удалён")
    return Path(SUDOERS_FILE)

def remove_permissions() -> str:
    removed = []
    for f in (SUDOERS_FILE, LEGACY_SUDOERS_FILE):
        if Path(f).exists():
            firewall.run(["rm", "-f", f]); removed.append(f)
    if Path(DOAS_CONF).exists() and "Zapret Discord YouTube" in Path(DOAS_CONF).read_text():
        lines = [l for l in Path(DOAS_CONF).read_text().splitlines()
                 if "Zapret Discord YouTube" not in l and "permit nopass" not in l or "zapret" not in l.lower()]
        tmp = Path(f"/tmp/{SERVICE_NAME}-doas.tmp"); tmp.write_text("\n".join(lines) + "\n")
        firewall.run(["install", "-m", "644", str(tmp), DOAS_CONF]); removed.append(DOAS_CONF)
    return ", ".join(removed) or "настройки не найдены"

def permissions_status() -> str:
    found = next((f for f in (SUDOERS_FILE, LEGACY_SUDOERS_FILE) if Path(f).exists()), None)
    out = [f"sudoers: {found}" if found else "sudoers: не настроен"]
    has_doas = Path(DOAS_CONF).exists() and "Zapret Discord YouTube" in Path(DOAS_CONF).read_text()
    out.append(f"doas: {'настроен' if has_doas else 'не настроен'}")
    return "\n".join(out)
