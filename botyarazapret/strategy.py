"""Парсинг .bat-стратегий Flowseal — порт parse_bat_file()/get_strategies() из старого common.sh.

Механика сохранена 1-в-1: из .bat берутся --wf-tcp/--wf-udp (порты для файрвола),
а каждая секция `--filter-... ... --new` превращается в аргументы одного запуска nfqws.
"""
from __future__ import annotations
import re, shlex
from dataclasses import dataclass
from pathlib import Path
from .constants import GAME_FILTER_OFF_PORTS, GAME_FILTER_PORTS
from .paths import PATHS

_RU = str.maketrans({
    "а":"a","б":"b","в":"v","г":"g","д":"d","е":"e","ё":"yo","ж":"zh","з":"z","и":"i","й":"y",
    "к":"k","л":"l","м":"m","н":"n","о":"o","п":"p","р":"r","с":"s","т":"t","у":"u","ф":"f",
    "х":"h","ц":"ts","ч":"ch","ш":"sh","щ":"sch","ъ":"","ы":"y","ь":"","э":"e","ю":"yu","я":"ya"})

def transliterate_filename(name: str) -> str:
    """Порт src/rename_bat.sh: транслит + lower + пробелы/скобки -> '_'."""
    out = name.translate(_RU | {c.upper(): v.capitalize() for c, v in
        zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя", ["a","b","v","g","d","e","yo","zh","z","i","y","k","l","m","n","o","p","r","s","t","u","f","h","ts","ch","sh","sch","","y","","e","yu","ya"])})
    out = re.sub(r"[\s()]+", "_", out.lower())
    return re.sub(r"_{2,}", "_", out).replace("_.bat", ".bat")

def list_strategies(paths=PATHS) -> list[str]:
    names: set[str] = set()
    if paths.custom_strategies_dir.is_dir():
        names |= {p.name for p in paths.custom_strategies_dir.glob("*.bat")}
    if paths.repo_dir.is_dir():
        names |= {p.name for p in paths.repo_dir.glob("general*.bat")}
        names |= {p.name for p in paths.repo_dir.glob("discord*.bat")}
    return sorted(names)

def strategy_path(name: str, paths=PATHS) -> Path | None:
    for base in (paths.custom_strategies_dir, paths.repo_dir):
        p = base / name
        if p.is_file():
            return p
    return None

def normalize_strategy(query: str, paths=PATHS) -> str | None:
    variants = {query, f"{query}.bat", f"general_{query}", f"general_{query}.bat"}
    for name in list_strategies(paths):
        if name in variants or name.lower() in {v.lower() for v in variants}:
            return name
    return None

@dataclass
class ParsedStrategy:
    tcp_ports: str
    udp_ports: str
    nfqws_params: list[list[str]]  # по списку argv на каждую --new секцию

def parse_bat_file(path: Path, *, gamefilter_tcp=False, gamefilter_udp=False, repo_dir=None) -> ParsedStrategy:
    repo_dir = Path(repo_dir or PATHS.repo_dir)
    content = Path(path).read_text(encoding="utf-8", errors="ignore").replace("\r", "")
    use_gf = gamefilter_tcp or gamefilter_udp
    content = content.replace("%BIN%", f"{repo_dir}/bin/").replace("%LISTS%", f"{repo_dir}/lists/")
    if use_gf:
        content = content.replace("%GameFilterTCP%", GAME_FILTER_PORTS if gamefilter_tcp else GAME_FILTER_OFF_PORTS)
        content = content.replace("%GameFilterUDP%", GAME_FILTER_PORTS if gamefilter_udp else GAME_FILTER_OFF_PORTS)
        content = content.replace("%GameFilter%", GAME_FILTER_PORTS)
    else:
        content = re.sub(r",?%GameFilter(?:TCP|UDP)?%,?", "", content)
    # Склеиваем продолжения строк `^` как это делает cmd.exe
    content = re.sub(r"\^\s*\n", " ", content).replace("^", " ")
    for var, label in (("--wf-tcp=", "tcp"), ("--wf-udp=", "udp")):
        if content.count(var) != 1:
            raise ValueError(f"В {path.name}: ожидается ровно один {var} (найдено {content.count(var)})")
    tcp = re.search(r"--wf-tcp=([0-9,\-]+)", content).group(1)
    udp = re.search(r"--wf-udp=([0-9,\-]+)", content).group(1)
    sections: list[list[str]] = []
    for chunk in re.split(r"--new\b", content):
        chunk = chunk.strip()
        m = re.search(r"--filter-(?:tcp|udp)=[0-9,%\-]+", chunk)
        if not m:
            continue
        tail = chunk[m.start():]
        # Отрезаем мусор после запуска winws.exe / служебные строки .bat
        tail = re.split(r"\n(?:@|echo|set |cd |call |start )", tail)[0]
        try:
            tokens = shlex.split(tail)
        except ValueError:
            tokens = tail.split()
        tokens = [t.replace("=!=", "=!") if False else t for t in tokens]
        if tokens:
            sections.append(tokens)
    if not sections:
        raise ValueError(f"В {path.name} не найдено ни одной секции --filter-...")
    return ParsedStrategy(tcp, udp, sections)
