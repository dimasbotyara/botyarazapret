"""Быстрая проверка доменов на asyncio (stdlib, без aiohttp).

TCP/TLS-проверка использует только стандартную библиотеку.  QUIC/HTTP3
проверяется через curl, если он собран с поддержкой HTTP/3; иначе результат
помечается как skipped и не считается неудачей при автоподборе стратегий.
"""
from __future__ import annotations

import asyncio
import math
import shutil
import ssl
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from .config import normalize_domain
from .constants import ACCEPTABLE_HTTP


@dataclass
class CheckResult:
    domain: str
    ok: bool
    status: int | None = None
    proto: str = "tcp"
    error: str = ""
    skipped: bool = False

    @property
    def mark(self) -> str:
        if self.skipped:
            return "◌"
        return "✓" if self.ok else "✗"


def _parse_target(target: str):
    """Parse a target; callers turn malformed input into a failed CheckResult."""
    target = normalize_domain(target)
    if not target:
        raise ValueError("empty target")
    # Bare IPv6 addresses need brackets when turned into a URL.
    if not target.lower().startswith(("http://", "https://")) and target.count(":") > 1 and not target.startswith("["):
        target = f"[{target}]"
    url = target if target.lower().startswith(("http://", "https://")) else f"https://{target}"
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("invalid URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError("userinfo is not supported")
    # Accessing .port validates malformed and out-of-range ports.
    parsed_port = parts.port
    port = parsed_port if parsed_port is not None else (443 if parts.scheme == "https" else 80)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return target, parts, parts.hostname, port, path


async def _close_writer(writer, timeout: float) -> None:
    if writer is None:
        return
    try:
        writer.close()
        await asyncio.wait_for(writer.wait_closed(), max(0.1, min(timeout, 1.0)))
    except Exception:
        # The network result is more useful than a secondary close error.
        pass


async def _check_one(target: str, timeout: float, sem: asyncio.Semaphore) -> CheckResult:
    target = normalize_domain(target)
    writer = None
    status = None
    proto = "tcp"
    try:
        target, parts, host, port, path = _parse_target(target)
        scheme = parts.scheme
        async with sem:
            ctx = ssl.create_default_context() if scheme == "https" else None
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port, ssl=ctx, server_hostname=host if ctx else None), timeout
            )
            host_header = f"[{host}]" if ":" in host else host
            default_port = 443 if scheme == "https" else 80
            if port != default_port:
                host_header += f":{port}"
            req = (
                f"GET {path} HTTP/1.1\r\nHost: {host_header}\r\nUser-Agent: botyarazapret\r\n"
                "Connection: close\r\n\r\n"
            ).encode()
            writer.write(req)
            await asyncio.wait_for(writer.drain(), timeout)
            line = await asyncio.wait_for(reader.readline(), timeout)
            fields = line.split()
            if len(fields) < 2:
                raise ValueError("empty HTTP status line")
            status = int(fields[1])
            ok = status in ACCEPTABLE_HTTP
            # For YouTube one status code is not enough: the body must contain
            # the service marker, just like check_youtube_main() in the old script.
            if ok and "youtube." in host:
                body = await asyncio.wait_for(reader.read(65536), timeout)
                ok = b"youtube" in body.lower()
            return CheckResult(target, ok, status, proto=proto)
    except Exception as exc:
        return CheckResult(target, False, status, proto=proto, error=type(exc).__name__)
    finally:
        await _close_writer(writer, timeout)


_quic_supported: bool | None = None


async def _kill_process(process) -> None:
    if process is None:
        return
    try:
        if process.returncode is None:
            process.kill()
        await process.communicate()
    except Exception:
        pass


async def _curl_has_http3() -> bool:
    global _quic_supported
    if _quic_supported is None:
        _quic_supported = False
        curl = shutil.which("curl")
        if curl:
            process = None
            try:
                process = await asyncio.create_subprocess_exec(
                    curl, "--version", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
                )
                out, _ = await asyncio.wait_for(process.communicate(), 5)
                _quic_supported = b"HTTP3" in out.upper()
            except Exception:
                _quic_supported = False
            finally:
                if process is not None and process.returncode is None:
                    await _kill_process(process)
    return _quic_supported


async def _check_quic(target: str, timeout: float, sem: asyncio.Semaphore) -> CheckResult:
    target = normalize_domain(target)
    try:
        _, parts, _, _, _ = _parse_target(target)
        # HTTP/3 is HTTPS even when the TCP check was requested with http://.
        url = urlunsplit(("https", parts.netloc, parts.path or "/", parts.query, ""))
    except Exception as exc:
        return CheckResult(target, False, None, "quic", type(exc).__name__)
    if not await _curl_has_http3():
        return CheckResult(target, False, None, "quic", "curl без --http3, пропущено", skipped=True)
    async with sem:
        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                shutil.which("curl") or "curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
                "--http3", "--connect-timeout", str(max(0.1, timeout)),
                "--max-time", str(max(0.1, timeout)), "--", url,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                out, _ = await asyncio.wait_for(process.communicate(), timeout + 2)
            except asyncio.TimeoutError:
                await _kill_process(process)
                return CheckResult(target, False, None, "quic", "TimeoutError")
            code = int(out.decode().strip() or 0)
            return CheckResult(target, code in ACCEPTABLE_HTTP, code or None, "quic")
        except Exception as exc:
            if process is not None and process.returncode is None:
                await _kill_process(process)
            return CheckResult(target, False, None, "quic", type(exc).__name__)


async def check_domains(domains, *, timeout=5.0, concurrency=16, check_quic=False) -> list[CheckResult]:
    """Все домены — параллельно. TCP всегда, QUIC добавляется в тот же gather."""
    domains = [domains] if isinstance(domains, str) else list(domains or [])
    timeout = float(timeout)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a finite positive number")
    sem = asyncio.Semaphore(max(1, int(concurrency)))
    jobs = [_check_one(d, timeout, sem) for d in domains]
    if check_quic:
        jobs += [_check_quic(d, timeout, sem) for d in domains]
    return await asyncio.gather(*jobs)


def check_domains_sync(domains, **kw) -> list[CheckResult]:
    return asyncio.run(check_domains(domains, **kw))
