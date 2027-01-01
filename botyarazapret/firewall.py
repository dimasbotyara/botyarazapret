"""Бэкенды файрвола: порт 00-nftables.sh и 01-iptables.sh.

Правила те же, что были в bash: первые пакеты соединения (connbytes 1:6 / ct packets 1-6)
уходят в NFQUEUE №220, ответы (1:3) — тоже, пакеты с fwmark nfqws не трогаем.
"""
from __future__ import annotations

import shutil
import subprocess

from .constants import (
    IPT_CHAIN, IPT_CHAIN_REPLY, IPT_TABLE, NFT_CHAIN, NFT_CHAIN_PRE,
    NFT_MARK, NFT_QUEUE_NUM, NFT_RULE_COMMENT, NFT_TABLE,
)


def elevate_cmd() -> list[str]:
    import os
    if os.geteuid() == 0:
        return []
    for tool in ("sudo", "doas"):
        if shutil.which(tool):
            return [tool]
    raise RuntimeError("Не найден sudo/doas, а root-прав нет")


def run(cmd: list[str], check=False) -> subprocess.CompletedProcess:
    return subprocess.run(elevate_cmd() + [str(c) for c in cmd],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=check)


class NftablesBackend:
    name = "nftables"

    @staticmethod
    def available() -> bool:
        return bool(shutil.which("nft"))

    def setup(self, tcp, udp, interface="any"):
        self.clear()
        # Each nft token must be a separate argv item.  Passing
        # 'oifname "eth0"' as one item makes nft reject interface rules.
        oif = ["oifname", interface] if interface not in ("", "any") else []
        iif = ["iifname", interface] if interface not in ("", "any") else []
        run(["nft", "add", "table", *NFT_TABLE.split()], check=True)
        run(["nft", "add", "chain", *NFT_TABLE.split(), NFT_CHAIN, "{", "type", "filter", "hook", "postrouting", "priority", "mangle;", "}"], check=True)
        run(["nft", "add", "chain", *NFT_TABLE.split(), NFT_CHAIN_PRE, "{", "type", "filter", "hook", "prerouting", "priority", "filter;", "}"], check=True)
        for proto, ports, clause in (("tcp", tcp, oif), ("udp", udp, oif)):
            if ports:
                run(["nft", "add", "rule", *NFT_TABLE.split(), NFT_CHAIN, *clause,
                     "meta", "mark", "and", NFT_MARK, "==", "0", proto, "dport", "{" + ports + "}",
                     "ct", "original", "packets", "1-6", "queue", "num", str(NFT_QUEUE_NUM), "bypass",
                     "comment", f'"{NFT_RULE_COMMENT}"'], check=True)
        if tcp:
            run(["nft", "add", "rule", *NFT_TABLE.split(), NFT_CHAIN_PRE, *iif,
                 "tcp", "sport", "{" + tcp + "}", "ct", "reply", "packets", "1-3",
                 "queue", "num", str(NFT_QUEUE_NUM), "bypass", "comment", f'"{NFT_RULE_COMMENT}"'], check=True)

    def clear(self):
        # Check the exact table instead of searching arbitrary output for a
        # substring (which can match an unrelated table name).
        result = run(["nft", "list", "table", *NFT_TABLE.split()])
        if result.returncode == 0:
            run(["nft", "delete", "table", *NFT_TABLE.split()], check=True)


class IptablesBackend:
    name = "iptables"

    @staticmethod
    def _commands() -> list[str]:
        # ip6tables is not installed on every IPv4-only system.
        return [cmd for cmd in ("iptables", "ip6tables") if shutil.which(cmd)]

    @staticmethod
    def available() -> bool:
        return bool(IptablesBackend._commands())

    @staticmethod
    def _ports(ports: str) -> str:  # {80,443-8443} -> 80,443:8443
        return ports.replace("{", "").replace("}", "").replace("-", ":")

    def _clear_one(self, cmd):
        for hook, chain in (("POSTROUTING", IPT_CHAIN), ("PREROUTING", IPT_CHAIN_REPLY)):
            # Remove every jump, not just the first one; a failed delete must
            # not be followed by flushing a chain that is still referenced.
            for _ in range(32):
                result = run([cmd, "-t", IPT_TABLE, "-D", hook, "-j", chain])
                if result.returncode != 0:
                    break
            run([cmd, "-t", IPT_TABLE, "-F", chain])
            run([cmd, "-t", IPT_TABLE, "-X", chain])

    def setup(self, tcp, udp, interface="any"):
        commands = self._commands()
        if not commands:
            raise RuntimeError("Не установлен ни iptables, ни ip6tables")
        oif = ["-o", interface] if interface not in ("", "any") else []
        # Reply packets arrive through the input interface in PREROUTING;
        # using -o here would make the reply rule ineffective.
        iif = ["-i", interface] if interface not in ("", "any") else []
        for cmd in commands:
            self._clear_one(cmd)
            run([cmd, "-t", IPT_TABLE, "-N", IPT_CHAIN], check=True)
            run([cmd, "-t",IPT_TABLE, "-A", "POSTROUTING", "-j", IPT_CHAIN], check=True)
            for proto, ports in (("tcp", tcp), ("udp", udp)):
                if ports:
                    run([cmd, "-t", IPT_TABLE, "-A", IPT_CHAIN, *oif, "-p", proto, "-m", "multiport",
                         "--dports", self._ports(ports), "-m", "connbytes", "--connbytes-dir=original",
                         "--connbytes-mode=packets", "--connbytes", "1:6", "-m", "mark", "!", "--mark", NFT_MARK,
                         "-j", "NFQUEUE", "--queue-num", str(NFT_QUEUE_NUM), "--queue-bypass"], check=True)
            if tcp:
                run([cmd, "-t", IPT_TABLE, "-N", IPT_CHAIN_REPLY], check=True)
                run([cmd, "-t", IPT_TABLE, "-A", "PREROUTING", "-j", IPT_CHAIN_REPLY], check=True)
                run([cmd, "-t", IPT_TABLE, "-A", IPT_CHAIN_REPLY, *iif, "-p", "tcp", "-m", "multiport",
                     "--sports", self._ports(tcp), "-m", "connbytes", "--connbytes-dir=reply",
                     "--connbytes-mode=packets", "--connbytes", "1:3", "-m", "mark", "!", "--mark", NFT_MARK,
                     "-j", "NFQUEUE", "--queue-num", str(NFT_QUEUE_NUM), "--queue-bypass"], check=True)

    def clear(self):
        for cmd in self._commands():
            self._clear_one(cmd)


BACKENDS = {"nftables": NftablesBackend, "iptables": IptablesBackend}


def get_backend(name="auto"):
    if name != "auto":
        cls = BACKENDS.get(name)
        if cls is None or not cls.available():
            raise RuntimeError(f"Бэкенд файрвола '{name}' недоступен")
        return cls()
    for cls in BACKENDS.values():  # порядок как раньше: nftables раньше iptables
        if cls.available():
            return cls()
    raise RuntimeError("Не установлен ни nftables, ни iptables")
