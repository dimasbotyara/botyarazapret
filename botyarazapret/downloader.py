"""Скачивание zapret-latest при первом запуске — отдельной команды больше нет.

nfqws: последний релиз bol-van/zapret с GitHub (или закреплённый v72.9).
Стратегии: архив Flowseal/zapret-discord-youtube с закреплённого коммита.
Всё — stdlib (urllib/tarfile), прогресс отдаётся колбэком в TUI/CLI.
"""
from __future__ import annotations

import io
import json
import os
import platform
import shutil
import tarfile
import tempfile
import urllib.request
import uuid
from pathlib import Path, PurePosixPath

from .constants import STRATEGIES_REV, ZAPRET_REPO
from .paths import PATHS
from .strategy import transliterate_filename


def deps_present(paths=PATHS) -> bool:
    return paths.nfqws.is_file() and paths.repo_dir.is_dir() and any(
        p.name.lower() != "service.bat" for p in paths.repo_dir.glob("*.bat")
    )


def detect_platform() -> str:
    arch = platform.machine().lower()
    table = {"x86_64": "linux-x86_64", "amd64": "linux-x86_64", "i686": "linux-x86", "i386": "linux-x86",
             "aarch64": "linux-arm64", "arm64": "linux-arm64", "armv7l": "linux-arm", "armv6l": "linux-arm",
             "mips64": "linux-mips64", "mips64el": "linux-mips64el", "mipsel": "linux-mipsel", "mips": "linux-mips"}
    if arch in table:
        return table[arch]
    if arch.startswith("ppc"):
        return "linux-ppc"
    raise RuntimeError(f"Неподдерживаемая архитектура: {arch}")


def _get(url: str, progress=None, label="", attempts=3) -> bytes:
    last = None
    for _ in range(max(1, attempts)):
        try:
            return _get_once(url, progress, label)
        except Exception as exc:  # временный сбой сети — повторяем, как curl -fL
            last = exc
    raise RuntimeError(f"Не удалось скачать {url}: {last}")


def _get_once(url: str, progress=None, label="") -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "botyarazapret"})
    # Without a timeout a broken network can hang the first-run/TUI forever.
    with urllib.request.urlopen(req, timeout=30) as resp:
        total, data, done = int(resp.headers.get("Content-Length") or 0), io.BytesIO(), 0
        while chunk := resp.read(1 << 16):
            data.write(chunk)
            done += len(chunk)
            if progress:
                progress(label, done, total)
    return data.getvalue()


def resolve_latest_tag() -> str:
    raw = _get(f"https://api.github.com/repos/{ZAPRET_REPO}/releases/latest")
    return json.loads(raw)["tag_name"]


def _archive_relative_path(name: str) -> Path | None:
    """Strip the archive's top-level directory and reject unsafe paths."""
    parts = PurePosixPath(name.replace("\\", "/")).parts
    if len(parts) < 2 or parts[0] in ("/", ".."):
        return None
    relative = parts[1:]
    if not relative or any(part in ("", ".", "..") for part in relative):
        raise ValueError(f"Небезопасный путь в архиве стратегий: {name}")
    path = Path(*relative)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Небезопасный путь в архиве стратегий: {name}")
    return path


def _extract_strategies(blob: bytes, destination: Path) -> None:
    """Extract regular files without tarfile's version-dependent filter API.

    Python 3.10 is supported by the project, while `filter='data'` is not
    available on every supported interpreter.  The Flowseal archive contains
    only regular files/directories; links and special files are not extracted.
    """
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        for member in tar.getmembers():
            relative = _archive_relative_path(member.name)
            if relative is None:
                continue
            target = destination / relative
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                if source is None:
                    raise RuntimeError(f"Не удалось прочитать {member.name} из архива стратегий")
                with source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
                target.chmod(member.mode & 0o777)
            # Do not follow symlinks/hardlinks from an archive.  They are not
            # needed by the pinned Flowseal strategy archive.


def _replace_directory(staging: Path, target: Path) -> None:
    # Never delete a predictable "*.old" directory belonging to somebody else.
    backup = target.with_name(f".{target.name}.{uuid.uuid4().hex}.old")
    had_target = target.exists() or target.is_symlink()
    if had_target:
        target.rename(backup)
    try:
        staging.rename(target)
    except Exception:
        if had_target and (backup.exists() or backup.is_symlink()) and not target.exists() and not target.is_symlink():
            backup.rename(target)
        raise
    else:
        if backup.is_symlink() or backup.is_file():
            backup.unlink()
        elif backup.exists():
            shutil.rmtree(backup)


def download_all(version="latest", strategies_rev="", progress=None, paths=PATHS) -> None:
    paths.ensure()
    version = version or "latest"
    tag = resolve_latest_tag() if version == "latest" else version
    platform_name = detect_platform()
    archive = _get(f"https://github.com/{ZAPRET_REPO}/releases/download/{tag}/zapret-{tag}.tar.gz", progress, "nfqws")
    suffix = f"binaries/{platform_name}/nfqws"
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        member = next((m for m in tar.getmembers() if m.name.replace("\\", "/").endswith(suffix)), None)
        if member is None:
            raise RuntimeError(f"nfqws для {platform_name} не найден в релизе {tag}")
        source = tar.extractfile(member)
        if source is None:
            raise RuntimeError(f"nfqws для {platform_name} не найден в релизе {tag}")
        binary = source.read()

    rev = strategies_rev or STRATEGIES_REV
    blob = _get(f"https://github.com/Flowseal/zapret-discord-youtube/archive/{rev}.tar.gz", progress, "стратегии")

    # Build the new strategy tree completely before removing the old one.  A
    # failed download or malformed archive must not destroy a working setup.
    staging = Path(tempfile.mkdtemp(prefix=".zapret-latest-", dir=paths.data_dir))
    try:
        _extract_strategies(blob, staging)
        if not any(p.name.lower() != "service.bat" for p in staging.glob("*.bat")):
            raise RuntimeError("Архив стратегий не содержит ни одной стратегии .bat")
        _replace_directory(staging, paths.repo_dir)
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    fd, tmp_name = tempfile.mkstemp(prefix=".nfqws-", dir=paths.data_dir)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(binary)
        os.chmod(tmp_name, 0o755)
        os.replace(tmp_name, paths.nfqws)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)

    for bat in paths.repo_dir.rglob("*.bat"):  # порт rename_bat.sh
        new = bat.with_name(transliterate_filename(bat.name))
        if new != bat and not new.exists():
            bat.rename(new)
    # Пользовательские списки: создаются в data, в lists/ кладём копии (nfqws работает от nobody)
    lists = paths.repo_dir / "lists"
    if lists.is_dir():
        for name in ("ipset-exclude-user.txt", "list-general-user.txt", "list-exclude-user.txt"):
            f = paths.user_lists_dir / name
            f.touch(exist_ok=True)
            f.chmod(0o644)
            shutil.copyfile(f, lists / name)
    if progress:
        progress("готово", 1, 1)


def list_zapret_versions(limit=20) -> list[str]:
    """Теги релизов bol-van/zapret, новые первыми."""
    raw = _get(f"https://api.github.com/repos/{ZAPRET_REPO}/releases?per_page={limit}")
    return [r["tag_name"] for r in json.loads(raw)]


def list_strategy_versions(limit=20) -> list[str]:
    raw = _get(f"https://api.github.com/repos/Flowseal/zapret-discord-youtube/tags?per_page={limit}")
    return [r["name"] for r in json.loads(raw)]
