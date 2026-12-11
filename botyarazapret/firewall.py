"""Бэкенды файрвола: порт 00-nftables.sh и 01-iptables.sh.

Правила те же, что были в bash: первые пакеты соединения (connbytes 1:6 / ct packets 1-6)
уходят в NFQUEUE №220, ответы (1:3) — тоже, пакеты с fwmark nfqws не трогаем.
"""
from __future__ import annotations
import shutil, subprocess
from .constants import *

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
    def available() -> bool: return bool(shutil.which("nft"))
    def setup(self, tcp, udp, interface="any"):
        self.clear()
        oif = f'oifname "{interface}"' if interface not in ("", "any") else ""
        iif = f'iifname "{interface}"' if interface not in ("", "any") else ""
        run(["nft", "add", "table", *NFT_TABLE.split()], check=True)
        run(["nft", "add", "chain", *NFT_TABLE.split(), NFT_CHAIN, "{", "type", "filter", "hook", "postrouting", "priority", "mangle;", "}"], check=True)
        run(["nft", "add", "chain", *NFT_TABLE.split(), NFT_CHAIN_PRE, "{", "type", "filter", "hook", "prerouting", "priority", "filter;", "}"], check=True)
        for proto, ports, clause in (("tcp", tcp, oif), ("udp", udp, oif)):
            if ports:
                run(["nft", "add", "rule", *NFT_TABLE.split(), NFT_CHAIN, *([clause] if clause else []),
                     "meta", "mark", "and", NFT_MARK, "==", "0", proto, "dport", "{" + ports + "}",
                     "ct", "original", "packets", "1-6", "queue", "num", str(NFT_QUEUE_NUM), "bypass",
                     "comment", f'"{NFT_RULE_COMMENT}"'], check=True)
        if tcp:
            run(["nft", "add", "rule", *NFT_TABLE.split(), NFT_CHAIN_PRE, *([iif] if iif else []),
                 "tcp", "sport", "{" + tcp + "}", "ct", "reply", "packets", "1-3",
                 "queue", "num", str(NFT_QUEUE_NUM), "bypass", "comment", f'"{NFT_RULE_COMMENT}"'], check=True)
    def clear(self):
        if "zapretunix" in run(["nft", "list", "tables"]).stdout:
            run(["nft", "delete", "table", *NFT_TABLE.split()])

class IptablesBackend:
    name = "iptables"
    @staticmethod
    def available() -> bool: return bool(shutil.which("iptables") and shutil.which("ip6tables"))
    @staticmethod
    def _ports(ports: str) -> str:  # {80,443-8443} -> 80,443:8443, как в bash ${p//-/:}
        return ports.replace("{", "").replace("}", "").replace("-", ":")
    def _clear_one(self, cmd):
        for args in (["-D", "POSTROUTING", "-j", IPT_CHAIN], ["-F", IPT_CHAIN], ["-X", IPT_CHAIN],
                     ["-D", "PREROUTING", "-j", IPT_CHAIN_REPLY], ["-F", IPT_CHAIN_REPLY], ["-X", IPT_CHAIN_REPLY]):
            run([cmd, "-t", IPT_TABLE, *args])
    def setup(self, tcp, udp, interface="any"):
        oif = ["-o", interface] if interface not in ("", "any") else []
        for cmd in ("iptables", "ip6tables"):
            self._clear_one(cmd)
            run([cmd, "-t", IPT_TABLE, "-N", IPT_CHAIN], check=True)
            run([cmd, "-t", IPT_TABLE, "-A", "POSTROUTING", "-j", IPT_CHAIN], check=True)
            for proto, ports in (("tcp", tcp), ("udp", udp)):
                if ports:
                    run([cmd, "-t", IPT_TABLE, "-A", IPT_CHAIN, *oif, "-p", proto, "-m", "multiport",
                         "--dports", self._ports(ports), "-m", "connbytes", "--connbytes-dir=original",
                         "--connbytes-mode=packets", "--connbytes", "1:6", "-m", "mark", "!", "--mark", NFT_MARK,
                         "-j", "NFQUEUE", "--queue-num", str(NFT_QUEUE_NUM), "--queue-bypass"], check=True)
            if tcp:
                run([cmd, "-t", IPT_TABLE, "-N", IPT_CHAIN_REPLY], check=True)
                run([cmd, "-t", IPT_TABLE, "-A", "PREROUTING", "-j", IPT_CHAIN_REPLY], check=True)
                run([cmd, "-t", IPT_TABLE, "-A", IPT_CHAIN_REPLY, *oif, "-p", "tcp", "-m", "multiport",
                     "--sports", self._ports(tcp), "-m", "connbytes", "--connbytes-dir=reply",
                     "--connbytes-mode=packets", "--connbytes", "1:3", "-m", "mark", "!", "--mark", NFT_MARK,
                     "-j", "NFQUEUE", "--queue-num", str(NFT_QUEUE_NUM), "--queue-bypass"], check=True)
    def clear(self):
        for cmd in ("iptables", "ip6tables"):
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
