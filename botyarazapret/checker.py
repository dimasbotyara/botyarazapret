"""Быстрая проверка доменов на asyncio (stdlib, без aiohttp).

Старый auto_tune.sh гонял curl по одному домену: N доменов = N последовательных ожиданий.
Здесь все домены проверяются одновременно (asyncio.gather + Semaphore):
время проверки стратегии ≈ время самого медленного домена, а не их сумма.
Для QUIC (HTTP/3) в stdlib нет клиента, поэтому при наличии curl --http3 он
вызывается как асинхронный подпроцесс; нет curl с HTTP/3 — QUIC помечается skipped.
"""
from __future__ import annotations
import asyncio, shutil, ssl
from dataclasses import dataclass
from .config import normalize_domain
from .constants import ACCEPTABLE_HTTP

@dataclass
class CheckResult:
    domain: str
    ok: bool
    status: int | None = None
    proto: str = "tcp"
    error: str = ""
    @property
    def mark(self) -> str: return "✓" if self.ok else "✗"

async def _check_one(target: str, timeout: float, sem: asyncio.Semaphore) -> CheckResult:
    target = normalize_domain(target)
    url = target if "://" in target else f"https://{target}"
    proto, _, rest = url.partition("://")
    hostport, _, path = rest.partition("/")
    host, _, port_s = hostport.partition(":")
    port = int(port_s) if port_s else (443 if proto == "https" else 80)
    async with sem:
        try:
            ctx = ssl.create_default_context() if proto == "https" else None
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port, ssl=ctx, server_hostname=host if ctx else None), timeout)
            req = (f"GET /{path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: botyarazapret\r\n"
                   "Connection: close\r\n\r\n").encode()
            writer.write(req); await writer.drain()
            line = await asyncio.wait_for(reader.readline(), timeout)
            status = int(line.split()[1]) if len(line.split()) > 1 else None
            ok = status in ACCEPTABLE_HTTP
            # Порт check_youtube_main(): для YouTube одного кода мало — в теле должно быть "youtube"
            if ok and "youtube." in host:
                body = await asyncio.wait_for(reader.read(65536), timeout)
                ok = b"youtube" in body.lower()
            writer.close(); await writer.wait_closed()
            return CheckResult(target, ok, status)
        except Exception as e:  # сеть/TLS/таймаут — просто "не работает"
            return CheckResult(target, False, None, error=type(e).__name__)

_quic_supported: bool | None = None
async def _curl_has_http3() -> bool:
    global _quic_supported
    if _quic_supported is None:
        _quic_supported = False
        if shutil.which("curl"):
            p = await asyncio.create_subprocess_exec("curl", "--version",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _ = await p.communicate()
            _quic_supported = b"HTTP3" in out
    return _quic_supported

async def _check_quic(target: str, timeout: float, sem: asyncio.Semaphore) -> CheckResult:
    target = normalize_domain(target)
    if not await _curl_has_http3():
        return CheckResult(target, False, None, "quic", "curl без --http3, пропущено")
    async with sem:
        try:
            p = await asyncio.create_subprocess_exec("curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
                "--http3", "--connect-timeout", str(int(timeout)), "--max-time", str(int(timeout)),
                f"https://{target}", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _ = await asyncio.wait_for(p.communicate(), timeout + 2)
            code = int(out.decode().strip() or 0)
            return CheckResult(target, code in ACCEPTABLE_HTTP, code or None, "quic")
        except Exception as e:
            return CheckResult(target, False, None, "quic", type(e).__name__)

async def check_domains(domains, *, timeout=5.0, concurrency=16, check_quic=False) -> list[CheckResult]:
    """Все домены — параллельно. TCP всегда, QUIC добавляется в тот же gather."""
    sem = asyncio.Semaphore(max(1, concurrency))
    jobs = [_check_one(d, timeout, sem) for d in domains]
    if check_quic:
        jobs += [_check_quic(d, timeout, sem) for d in domains]
    return await asyncio.gather(*jobs)

def check_domains_sync(domains, **kw) -> list[CheckResult]:
    return asyncio.run(check_domains(domains, **kw))
