"""Системный сервис, ярлык и sudoers — порты init-backends/*.sh, desktop.sh, permissions.sh."""
from __future__ import annotations
import os, shlex, shutil, subprocess, tempfile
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
    # Do not use a predictable /tmp filename: it is shared between users and
    # can be a symlink.  install(1) still performs the privileged copy.
    fd, tmp_name = tempfile.mkstemp(prefix=f".{SERVICE_NAME}.", dir="/tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
        firewall.run(["install", "-m", f"{mode:o}", tmp_name, path], check=True)
    finally:
        Path(tmp_name).unlink(missing_ok=True)

def install_service() -> str:
    init, cmd = detect_init(), shlex.join(ENTRY)
    if init == "systemd":
        _write(f"/etc/systemd/system/{SERVICE_NAME}.service",
               f"[Unit]\nDescription=Zapret Discord YouTube (nfqws)\nAfter=network-online.target\nWants=network-online.target\n\n"
               f"[Service]\nType=simple\nUser=root\nExecStart={cmd} daemon\nExecStop={cmd} kill\nRestart=on-failure\nRestartSec=2\n\n[Install]\nWantedBy=multi-user.target\n")
        firewall.run(["systemctl", "daemon-reload"], check=True)
        firewall.run(["systemctl", "enable", "--now", SERVICE_NAME], check=True)
    elif init == "openrc":
        _write(f"/etc/init.d/{SERVICE_NAME}",
               f'#!/sbin/openrc-run\ndescription="Zapret Discord YouTube"\ncommand="/usr/bin/env"\ncommand_args="{shlex.join(ENTRY[1:])} daemon"\ncommand_background="yes"\npidfile="/run/{SERVICE_NAME}.pid"\ndepend() {{ need net; after firewall; }}\n', 0o755)
        _write(f"/etc/logrotate.d/{SERVICE_NAME}",
               f"/var/log/{SERVICE_NAME}.log {{\n daily\n rotate 7\n compress\n missingok\n notifempty\n copytruncate\n}}\n")
        firewall.run(["rc-update", "add", SERVICE_NAME, "default"], check=True)
        firewall.run(["rc-service", SERVICE_NAME, "start"], check=True)
    elif init in ("runit", "s6", "dinit"):
        svc_dir = {"runit": f"/etc/sv/{SERVICE_NAME}", "s6": f"/etc/s6/sv/{SERVICE_NAME}", "dinit": f"/etc/dinit.d"}[init]
        if init == "dinit":
            firewall.run(["mkdir", "-p", "/etc/dinit.d"], check=True)
            _write(f"/etc/dinit.d/{SERVICE_NAME}",
                   f"type = process\ncommand = {cmd} daemon\nstop-command = {cmd} kill\nwaits-for = network.target\nrestart = on-failure\nrestart-delay = 1\nrestart-limit-count = 5\n")
            firewall.run(["dinitctl", "start", SERVICE_NAME], check=True)
        else:
            firewall.run(["mkdir", "-p", svc_dir], check=True)
            _write(f"{svc_dir}/run", f"#!/bin/sh\nexec 2>&1\nexec {cmd} daemon\n", 0o755)
            _write(f"{svc_dir}/finish", f"#!/bin/sh\nexec {cmd} kill\n", 0o755)
            if init == "runit":
                firewall.run(["mkdir", "-p", "/var/service"], check=True)
                firewall.run(["ln", "-sfn", svc_dir, f"/var/service/{SERVICE_NAME}"], check=True)
            if init == "s6":
                firewall.run(["mkdir", "-p", f"{svc_dir}/log", f"/var/log/{SERVICE_NAME}", "/var/service"], check=True)
                _write(f"{svc_dir}/log/run", f"#!/bin/sh\nexec s6-log n20 s1000000 /var/log/{SERVICE_NAME}\n", 0o755)
                firewall.run(["ln", "-sfn", svc_dir, f"/var/service/{SERVICE_NAME}"], check=True)
                firewall.run(["s6-svc", "-u", f"/var/service/{SERVICE_NAME}"], check=True)
    else:
        raise RuntimeError(f"Неизвестная init-система: {init}")
    return init

def service_action(action: str) -> subprocess.CompletedProcess:
    if action == "remove":
        return remove_service()
    init = detect_init()
    table = {"systemd": ["systemctl", action, SERVICE_NAME],
             "openrc": ["rc-service", SERVICE_NAME, action],
             "dinit": ["dinitctl", action, SERVICE_NAME],
             "runit": ["sv", action, SERVICE_NAME],
             "s6": ["s6-svc", {"start": "-u", "stop": "-d", "restart": "-r"}.get(action, "-u"), f"/var/service/{SERVICE_NAME}"]}
    if init not in table or action not in ("start", "stop", "restart"):
        return subprocess.CompletedProcess([action], 1, stderr=f"Действие '{action}' не поддерживается для {init}")
    try:
        return firewall.run(table[init])
    except OSError as exc:
        return subprocess.CompletedProcess(table[init], 1, stderr=str(exc))


def remove_service() -> subprocess.CompletedProcess:
    # Stop is best-effort: a service that is already stopped must still be
    # removable.  Cleanup failures, on the other hand, are returned to the CLI.
    try:
        service_action("stop")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        pass
    init = detect_init()
    if init not in ("systemd", "openrc", "dinit", "runit", "s6"):
        return subprocess.CompletedProcess(["remove"], 1, stderr=f"Удаление сервиса не поддерживается для {init}")

    def cleanup(cmd):
        try:
            return firewall.run(cmd)
        except OSError as exc:
            return subprocess.CompletedProcess(cmd, 1, stderr=str(exc))

    results = []
    files = {"systemd": f"/etc/systemd/system/{SERVICE_NAME}.service",
             "openrc": f"/etc/init.d/{SERVICE_NAME}", "dinit": f"/etc/dinit.d/{SERVICE_NAME}"}.get(init)
    if files:
        results.append(cleanup(["rm", "-f", files]))
    if init == "openrc":
        results.append(cleanup(["rc-update", "del", SERVICE_NAME, "default"]))
        results.append(cleanup(["rm", "-f", f"/etc/logrotate.d/{SERVICE_NAME}"]))
    if init == "dinit":
        results.append(cleanup(["dinitctl", "disable", SERVICE_NAME]))
        results.append(cleanup(["dinitctl", "unload", SERVICE_NAME]))
    if init in ("runit", "s6"):
        results.append(cleanup(["rm", "-rf", f"/etc/sv/{SERVICE_NAME}" if init == "runit" else f"/etc/s6/sv/{SERVICE_NAME}",
                                f"/var/service/{SERVICE_NAME}"]))
    if init == "systemd":
        results.append(cleanup(["systemctl", "disable", SERVICE_NAME]))
        results.append(cleanup(["systemctl", "daemon-reload"]))
    failed = next((result for result in results if result.returncode), None)
    return failed or subprocess.CompletedProcess([], 0)

def service_status() -> str:
    init = detect_init()
    cmd = {"systemd": ["systemctl", "is-active", SERVICE_NAME], "openrc": ["rc-service", SERVICE_NAME, "status"],
           "runit": ["sv", "status", SERVICE_NAME], "dinit": ["dinitctl", "status", SERVICE_NAME],
           "s6": ["s6-svstat", f"/var/service/{SERVICE_NAME}"],
           "sysvinit": ["service", SERVICE_NAME, "status"]}.get(init)
    if not cmd: return "статус недоступен для этой init-системы"
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    except OSError as exc:
        return f"статус недоступен: {exc}"
    return (r.stdout or r.stderr).strip() or "неизвестно"

def desktop_path() -> Path:
    data_home = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(data_home) / "applications" / "zapret-discord-youtube.desktop"


def desktop_install(paths=PATHS) -> Path:
    target = desktop_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    exec_path = str(PROJECT_ROOT / "zapret.py").replace("\\", "\\\\").replace('"', '\\"')
    target.write_text("[Desktop Entry]\nVersion=1.0\nType=Application\nName=Zapret Discord YouTube\n"
                      "Comment=Обход замедления YouTube и Discord\n"
                      f"Exec=/usr/bin/env python3 \"{exec_path}\"\n"
                      "Icon=network-workgroup\nTerminal=true\nCategories=Network;System;\nKeywords=zapret;youtube;discord;dpi;\n",
                      encoding="utf-8")
    return target


def desktop_remove() -> Path:
    target = desktop_path()
    target.unlink(missing_ok=True)
    return target

SUDOERS_FILE = "/etc/sudoers.d/botyarazapret"
LEGACY_SUDOERS_FILE = "/etc/sudoers.d/zapret"  # имя из оригинального bash-порта, чистим при настройке
DOAS_CONF = "/etc/doas.conf"
DOAS_BEGIN = "# BEGIN botyarazapret"
DOAS_END = "# END botyarazapret"
DOAS_LEGACY_COMMENT = "# Zapret Discord YouTube - nopass"


def _doas_block(rules: list[str]) -> str:
    return "\n".join([DOAS_BEGIN, *rules, DOAS_END]) + "\n"


def _strip_doas_blocks(text: str, rules: list[str] | None = None) -> str:
    """Remove only this application's marked/legacy doas block."""
    lines = text.splitlines()
    result: list[str] = []
    own_rules = set(rules or [])
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if stripped == DOAS_BEGIN:
            end = next((i for i in range(index + 1, len(lines)) if lines[i].strip() == DOAS_END), None)
            if end is None:
                # A damaged marker must not cause the rest of doas.conf to be
                # deleted.  Preserve it and let the user repair the file.
                result.append(line)
                index += 1
                continue
            index = end + 1
            continue
        if stripped == DOAS_LEGACY_COMMENT:
            index += 1
            # Old blocks had no end marker.  Remove known generated rules,
            # but stop at the first unrelated permit rule instead of deleting
            # the user's entire doas configuration.
            while index < len(lines):
                candidate = lines[index]
                if not candidate.lstrip().startswith("permit nopass "):
                    break
                looks_own = any(token in candidate for token in (
                    "botyarazapret", "nfqws", "/nft", "/iptables", "/ip6tables", "/kill", "/pkill"
                ))
                if candidate not in own_rules and not looks_own:
                    break
                index += 1
            continue
        result.append(line)
        index += 1
    if not result:
        return ""
    return "\n".join(result).rstrip() + "\n"


def _cmd(name: str) -> str:
    return shutil.which(name) or f"/usr/bin/{name}"

def permissions_rules(user: str) -> tuple[list[str], list[str]]:
    """(sudoers-строки, doas-строки) — порт generate_sudoers_content/generate_doas_rules."""
    cmds = [_cmd("nft"), _cmd("iptables"), _cmd("ip6tables"), str(PATHS.nfqws), _cmd("kill")]
    sudoers = [f"{user} ALL=(root) NOPASSWD: {c} *" for c in cmds]
    sudoers.append(f"{user} ALL=(root) NOPASSWD: {_cmd('pkill')} -x nfqws")
    doas = [f"permit nopass {user} as root cmd {c}" for c in cmds]
    doas.append(f"permit nopass {user} as root cmd {_cmd('pkill')} args -x nfqws")
    return sudoers, doas

def setup_permissions(user: str = "") -> Path:
    """sudoers при sudo, правила в doas.conf при doas — как старый setup_permissions."""
    user = user or os.environ.get("SUDO_USER") or os.environ.get("USER", "")
    if not user:
        raise ValueError("Не удалось определить пользователя для правил привилегий")
    _, doas_rules = permissions_rules(user)
    if shutil.which("doas") and not shutil.which("sudo"):
        path = Path(DOAS_CONF)
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        existing = _strip_doas_blocks(existing, doas_rules).rstrip()
        content = (existing + "\n\n" if existing else "") + _doas_block(doas_rules)
        _write(DOAS_CONF, content, 0o644)
        return path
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
    path = Path(DOAS_CONF)
    if path.exists():
        text = path.read_text(encoding="utf-8")
        if any(marker in text for marker in (DOAS_BEGIN, DOAS_LEGACY_COMMENT)):
            user = os.environ.get("SUDO_USER") or os.environ.get("USER", "")
            _, rules = permissions_rules(user)
            _write(DOAS_CONF, _strip_doas_blocks(text, rules), 0o644)
            removed.append(DOAS_CONF)
    return ", ".join(removed) or "настройки не найдены"


def permissions_status() -> str:
    found = next((f for f in (SUDOERS_FILE, LEGACY_SUDOERS_FILE) if Path(f).exists()), None)
    out = [f"sudoers: {found}" if found else "sudoers: не настроен"]
    path = Path(DOAS_CONF)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    has_doas = any(marker in text for marker in (DOAS_BEGIN, DOAS_LEGACY_COMMENT))
    out.append(f"doas: {'настроен' if has_doas else 'не настроен'}")
    return "\n".join(out)
