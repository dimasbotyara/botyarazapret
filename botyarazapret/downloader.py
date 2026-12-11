"""Скачивание zapret-latest при первом запуске — отдельной команды больше нет.

nfqws: последний релиз bol-van/zapret с GitHub (или закреплённый v72.9).
Стратегии: архив Flowseal/zapret-discord-youtube с закреплённого коммита.
Всё — stdlib (urllib/tarfile), прогресс отдаётся колбэком в TUI/CLI.
"""
from __future__ import annotations
import io, json, platform, shutil, tarfile, urllib.request
from pathlib import Path
from .constants import STRATEGIES_REV, ZAPRET_RECOMMENDED_VERSION, ZAPRET_REPO
from .paths import PATHS
from .strategy import transliterate_filename

def deps_present(paths=PATHS) -> bool:
    return paths.nfqws.is_file() and paths.repo_dir.is_dir() and any(paths.repo_dir.glob("*.bat"))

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
    for _ in range(attempts):
        try:
            return _get_once(url, progress, label)
        except Exception as e:  # временный сбой сети — повторяем, как это делал curl -fL
            last = e
    raise RuntimeError(f"Не удалось скачать {url}: {last}")

def _get_once(url: str, progress=None, label="") -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "botyarazapret"})
    with urllib.request.urlopen(req) as resp:
        total, data, done = int(resp.headers.get("Content-Length") or 0), io.BytesIO(), 0
        while chunk := resp.read(1 << 16):
            data.write(chunk); done += len(chunk)
            if progress:
                progress(label, done, total)
    return data.getvalue()

def resolve_latest_tag() -> str:
    raw = _get(f"https://api.github.com/repos/{ZAPRET_REPO}/releases/latest")
    return json.loads(raw)["tag_name"]

def download_all(version="latest", strategies_rev="", progress=None, paths=PATHS) -> None:
    paths.ensure()
    tag = resolve_latest_tag() if version == "latest" else version
    archive = _get(f"https://github.com/{ZAPRET_REPO}/releases/download/{tag}/zapret-{tag}.tar.gz", progress, "nfqws")
    suffix = f"binaries/{detect_platform()}/nfqws"
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        member = next((m for m in tar.getmembers() if m.name.replace("\\", "/").endswith(suffix)), None)
        if member is None:
            raise RuntimeError(f"nfqws для {detect_platform()} не найден в релизе {tag}")
        src = tar.extractfile(member)
        paths.nfqws.write_bytes(src.read())
    paths.nfqws.chmod(0o755)
    rev = strategies_rev or STRATEGIES_REV
    blob = _get(f"https://github.com/Flowseal/zapret-discord-youtube/archive/{rev}.tar.gz", progress, "стратегии")
    if paths.repo_dir.exists():
        shutil.rmtree(paths.repo_dir)
    paths.repo_dir.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(blob)) as tar:
        for m in tar.getmembers():
            parts = Path(m.name).parts
            if len(parts) < 2 or ".." in parts:
                continue
            m.name = str(Path(*parts[1:]))
            tar.extract(m, paths.repo_dir, filter="data")
    for bat in paths.repo_dir.rglob("*.bat"):  # порт rename_bat.sh
        new = bat.with_name(transliterate_filename(bat.name))
        if new != bat and not new.exists():
            bat.rename(new)
    # Пользовательские списки: создаются в data, в lists/ кладём копии (nfqws работает от nobody)
    lists = paths.repo_dir / "lists"
    if lists.is_dir():
        for name in ("ipset-exclude-user.txt", "list-general-user.txt", "list-exclude-user.txt"):
            f = paths.user_lists_dir / name
            f.touch(exist_ok=True); f.chmod(0o644)
            shutil.copyfile(f, lists / name)
    if progress:
        progress("готово", 1, 1)


def list_zapret_versions(limit=20) -> list[str]:
    """Теги релизов bol-van/zapret, новые первыми (как git ls-remote --sort=-v:refname)."""
    raw = _get(f"https://api.github.com/repos/{ZAPRET_REPO}/releases?per_page={limit}")
    return [r["tag_name"] for r in json.loads(raw)]

def list_strategy_versions(limit=20) -> list[str]:
    raw = _get(f"https://api.github.com/repos/Flowseal/zapret-discord-youtube/tags?per_page={limit}")
    return [r["name"] for r in json.loads(raw)]
