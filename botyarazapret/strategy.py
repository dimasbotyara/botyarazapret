"""Парсинг .bat-стратегий Flowseal — порт parse_bat_file()/get_strategies() из старого common.sh.

Механика сохранена 1-в-1: из .bat берутся --wf-tcp/--wf-udp (порты для файрвола),
а каждая секция `--filter-... ... --new` превращается в аргументы одного запуска nfqws.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import Path

from .constants import GAME_FILTER_OFF_PORTS, GAME_FILTER_PORTS
from .paths import PATHS

_RU_CHARS = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "",
    "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}
# str.maketrans() returns integer keys.  Keep uppercase entries in the same
# representation; using a plain dict here silently ignores uppercase Cyrillic.
_RU = str.maketrans(_RU_CHARS)
_RU.update({ord(char.upper()): value for char, value in _RU_CHARS.items()})


def transliterate_filename(name: str) -> str:
    """Порт src/rename_bat.sh: транслит + lower + пробелы/скобки -> '_'."""
    out = name.translate(_RU).lower()
    out = re.sub(r"[\s()]+", "_", out)
    return re.sub(r"_{2,}", "_", out).replace("_.bat", ".bat")


def list_strategies(paths=PATHS) -> list[str]:
    names: set[str] = set()
    for base in (paths.custom_strategies_dir, paths.repo_dir):
        if base.is_dir():
            # service.bat is a helper, not an nfqws strategy.  Other .bat
            # files are strategies too (not only files starting with general).
            names |= {p.name for p in base.glob("*.bat") if p.name.lower() != "service.bat"}
    return sorted(names)


def strategy_path(name: str, paths=PATHS) -> Path | None:
    # A strategy name is a file name, never a path supplied by the user.
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        return None
    for base in (paths.custom_strategies_dir, paths.repo_dir):
        p = base / name
        if p.is_file():
            return p
    return None


def normalize_strategy(query: str, paths=PATHS) -> str | None:
    if not isinstance(query, str) or not query.strip():
        return None
    query = query.strip()
    normalized_file = transliterate_filename(query if query.lower().endswith(".bat") else query + ".bat")
    normalized = normalized_file[:-4] if normalized_file.lower().endswith(".bat") else normalized_file
    variants = {query, normalized, normalized_file}
    for value in tuple(variants):
        variants.update({f"{value}.bat", f"general_{value}", f"general_{value}.bat"})
    lowered = {v.lower() for v in variants}
    for name in list_strategies(paths):
        if name in variants or name.lower() in lowered:
            return name
    return None


@dataclass
class ParsedStrategy:
    tcp_ports: str
    udp_ports: str
    nfqws_params: list[list[str]]  # по списку argv на каждую --new секцию


def _strategy_command(content: str) -> str:
    """Leave only the nfqws command, not surrounding batch-file commands."""
    wf = re.search(r"--wf-tcp=", content)
    if not wf:
        return content
    first_filter = re.search(r"--filter-(?:tcp|udp)=", content[wf.end():])
    if not first_filter:
        return content
    command = content[wf.end() + first_filter.start():]
    # A non-continued line after the last strategy section can contain batch
    # commands.  They must not become nfqws arguments.
    return re.split(
        r"\n[ \t]*(?:@|echo\b|set\s|cd\s|call\b|start\b|exit\b|goto\b|rem\b|::|pause\b)",
        command,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]


def _split_bat_args(tail: str) -> list[str]:
    # shlex(posix=True) treats backslashes as escapes.  Batch files commonly
    # contain unquoted Windows paths, so protect those before tokenizing.
    if re.search(r"[A-Za-z]:", tail) and "\\" in tail:
        tail = tail.replace("\\", "\\\\")
    return shlex.split(tail, comments=False)


def parse_bat_file(path: Path, *, gamefilter_tcp=False, gamefilter_udp=False, repo_dir=None) -> ParsedStrategy:
    repo_dir = Path(repo_dir or PATHS.repo_dir)
    content = Path(path).read_text(encoding="utf-8", errors="ignore").replace("\r", "")
    content = content.replace("%BIN%", f"{repo_dir}/bin/").replace("%LISTS%", f"{repo_dir}/lists/")

    # service.bat sets both variables to 12 when GameFilter is disabled.  Do
    # not remove the placeholders: doing so leaves `--filter-udp=` empty and
    # causes the final UDP section to be silently discarded.
    tcp_gf = GAME_FILTER_PORTS if gamefilter_tcp else GAME_FILTER_OFF_PORTS
    udp_gf = GAME_FILTER_PORTS if gamefilter_udp else GAME_FILTER_OFF_PORTS
    content = content.replace("%GameFilterTCP%", tcp_gf)
    content = content.replace("%GameFilterUDP%", udp_gf)
    content = content.replace(
        "%GameFilter%", GAME_FILTER_PORTS if (gamefilter_tcp or gamefilter_udp) else GAME_FILTER_OFF_PORTS
    )

    # Склеиваем продолжения строк `^` как это делает cmd.exe.
    content = re.sub(r"\^[ \t]*\n", " ", content).replace("^", " ")
    command = _strategy_command(content)

    ports: dict[str, str] = {}
    for var, label in (("--wf-tcp=", "tcp"), ("--wf-udp=", "udp")):
        matches = re.findall(re.escape(var) + r"([0-9,\-]+)", content)
        if len(matches) != 1:
            raise ValueError(f"В {path.name}: ожидается ровно один {var} (найдено {len(matches)})")
        ports[label] = matches[0]

    sections: list[list[str]] = []
    for chunk in re.split(r"(?<!\S)--new(?!\S)", command):
        m = re.search(r"--filter-(?:tcp|udp)=[0-9,\-]+", chunk)
        if not m:
            if "--filter-" in chunk:
                raise ValueError(f"В {path.name}: повреждённая секция --filter-...")
            continue
        tail = chunk[m.start():]
        unresolved = re.findall(r"%[A-Za-z][A-Za-z0-9_]*%", tail)
        if unresolved:
            raise ValueError(f"В {path.name}: не подставлены переменные {', '.join(unresolved)}")
        try:
            tokens = _split_bat_args(tail)
        except ValueError as exc:
            raise ValueError(f"В {path.name}: ошибка кавычек в секции: {exc}") from exc
        if tokens:
            sections.append(tokens)
    if not sections:
        raise ValueError(f"В {path.name} не найдено ни одной секции --filter-...")
    return ParsedStrategy(ports["tcp"], ports["udp"], sections)
