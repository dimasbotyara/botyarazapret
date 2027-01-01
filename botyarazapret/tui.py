"""Curses-интерфейс: цвета, меню, чекбоксы сервисов, свои домены, пресеты, автозагрузка zapret-latest."""
from __future__ import annotations
import asyncio, curses
from . import downloader, services
from .checker import check_domains
from .config import SERVICES, AppConfig, normalize_domain
from .paths import PATHS
from .runner import ZapretRunner, cycle_ipset_mode, ipset_mode
from .strategy import list_strategies
from .tester import save_results, test_strategies

class UI:
    def __init__(self, stdscr):
        self.s = stdscr
        curses.curs_set(0); curses.start_color(); curses.use_default_colors()
        for i, (fg, bg) in enumerate([(curses.COLOR_CYAN, -1), (curses.COLOR_GREEN, -1),
                                      (curses.COLOR_RED, -1), (curses.COLOR_YELLOW, -1),
                                      (curses.COLOR_BLACK, curses.COLOR_CYAN), (curses.COLOR_MAGENTA, -1)], 1):
            curses.init_pair(i, fg, bg)
        self.C, self.G, self.R, self.Y, self.SEL, self.M = (curses.color_pair(i) for i in range(1, 7))
        stdscr.keypad(True)

    def draw(self, title, lines, sel=0, hint="↑/↓ — выбор • Enter — открыть • q — назад"):
        s = self.s; s.erase(); h, w = s.getmaxyx()
        if h < 2 or w < 2:
            return
        s.addstr(0, 0, " ZAPRET • Discord / YouTube ".ljust(min(w - 1, 60)), self.SEL | curses.A_BOLD)
        s.addstr(1, 0, title[:w - 1], self.C | curses.A_BOLD)
        for i, line in enumerate(lines[:h - 5]):
            attr = self.SEL if i == sel else curses.A_NORMAL
            if line.startswith("✓"): attr |= self.G
            if line.startswith("✗"): attr |= self.R
            try: s.addstr(3 + i, 2, line[:w - 4], attr)
            except curses.error: pass
        try: s.addstr(h - 1, 0, hint[:w - 1], self.Y)
        except curses.error: pass
        s.refresh()

    def menu(self, title, items) -> int | None:
        if not items:
            return None
        sel = 0
        while True:
            self.draw(title, items, sel)
            k = self.s.getch()
            if k in (ord("q"), 27): return None
            if k == curses.KEY_UP: sel = (sel - 1) % len(items)
            elif k == curses.KEY_DOWN: sel = (sel + 1) % len(items)
            elif k in (curses.KEY_ENTER, 10, 13): return sel

    def checkboxes(self, title, items, checked: set[int]) -> set[int] | None:
        if not items:
            return set(checked)
        sel = 0
        while True:
            lines = [f"[{'✓' if i in checked else ' '}] {t}" for i, t in enumerate(items)]
            self.draw(title, lines, sel, "↑/↓ • Пробел — отметить • Enter — готово • q — отмена")
            k = self.s.getch()
            if k in (ord("q"), 27): return None
            if k == curses.KEY_UP: sel = (sel - 1) % len(items)
            elif k == curses.KEY_DOWN: sel = (sel + 1) % len(items)
            elif k == ord(" "): checked ^= {sel}
            elif k in (curses.KEY_ENTER, 10, 13): return checked

    def text_input(self, title, initial="") -> str | None:
        curses.curs_set(1); self.s.erase()
        self.s.addstr(0, 0, title, self.C | curses.A_BOLD)
        self.s.addstr(2, 0, "> " + initial); self.s.refresh()
        buf = list(initial)
        while True:
            k = self.s.getch()
            if k == 27: curses.curs_set(0); return None
            if k in (10, 13): curses.curs_set(0); return "".join(buf).strip()
            if k in (curses.KEY_BACKSPACE, 127, 8) and buf: buf.pop()
            elif 32 <= k < 127 or k > 127: buf.append(chr(k))
            self.s.move(2, 2); self.s.clrtoeol(); self.s.addstr(2, 2, "".join(buf)); self.s.refresh()

    def message(self, title, lines):
        self.draw(title, lines, -1, "Любая клавиша — назад"); self.s.getch()

    def confirm(self, title) -> bool:
        return self.menu(title, ["Да", "Нет"]) == 0

def run_tui() -> None:
    cfg = AppConfig.load(); PATHS.ensure()
    def main(stdscr):
        ui = UI(stdscr)
        # П.4 ТЗ: никаких download-deps — при первом запуске сами предлагаем zapret-latest
        if not downloader.deps_present():
            if ui.confirm("nfqws и стратегии не найдены. Скачать zapret-latest сейчас?"):
                _download(ui, cfg)
            else:
                ui.message("Без зависимостей запуск недоступен", ["Скачать можно позже: главное меню → «Скачать/обновить zapret-latest»"])
        runner = ZapretRunner(cfg)
        while True:
            status = f"стратегия: {cfg.strategy or 'не выбрана'} • интерфейс: {cfg.interface} • backend: {cfg.firewall_backend}"
            choice = ui.menu(f"Главное меню   ({status})", [
                "▶ Запустить zapret", "■ Остановить zapret (kill)", "🧪 Тест стратегий по пресету (asyncio)",
                "⚡ Быстрая проверка доменов (без стратегии)", "☑ Сервисы и свои домены",
                "🎛 Пресеты тестирования", "⚙ Настройки (стратегия / интерфейс / GameFilter / backend)",
                "🧩 Системный сервис", "⬇ Скачать/обновить zapret-latest", "Выход"])
            if choice is None or choice == 9: return
            try:
                if choice == 0:
                    if not cfg.strategy: ui.message("Сначала выберите стратегию", ["Откройте «Настройки»"]); continue
                    runner.start(); ui.message("zapret запущен ✓", [f"Стратегия: {cfg.strategy}", "Остановка — пункт «Остановить» или Ctrl+C в CLI-режиме run"])
                elif choice == 1: runner.stop(); ui.message("Остановлено", ["nfqws убит, правила файрвола очищены"])
                elif choice == 2: _test_screen(ui, cfg)
                elif choice == 3: _check_screen(ui, cfg)
                elif choice == 4: _services_screen(ui, cfg)
                elif choice == 5: _presets_screen(ui, cfg)
                elif choice == 6: _settings_screen(ui, cfg)
                elif choice == 7: _service_screen(ui, cfg)
                elif choice == 8: _download(ui, cfg)
            except Exception as e:
                ui.message("Ошибка", [str(e)])
            cfg.save()
    curses.wrapper(main)

def _download(ui: UI, cfg: AppConfig):
    lines = ["Скачиваю zapret-latest…"]
    def progress(label, done, total):
        lines[0] = f"{label}: {done // 1024} КБ" + (f" / {total // 1024} КБ" if total else "")
        ui.draw("Загрузка зависимостей", lines, -1, "Подождите…")
    downloader.download_all(cfg.zapret_version, cfg.strategies_rev, progress)
    ui.message("Готово ✓", [f"nfqws: {PATHS.nfqws}", f"Стратегии: {PATHS.repo_dir}", f"Конфиг: {PATHS.config_file}"])

def _services_screen(ui: UI, cfg: AppConfig):
    while True:
        keys = list(SERVICES)
        checked = {keys.index(k) for k in cfg.selected_services if k in keys}
        result = ui.checkboxes("Сервисы для проверки (сохраняются в ~/.config)", [SERVICES[k]["title"] for k in keys], checked)
        if result is None: return
        cfg.selected_services = [keys[i] for i in sorted(result)]; cfg.save()
        act = ui.menu("Свои домены", [f"Добавить домен (сейчас: {len(cfg.custom_domains)})", "Удалить домен", "Назад"])
        if act == 0:
            d = ui.text_input("Домен, например example.com:")
            if d and normalize_domain(d) not in cfg.custom_domains:
                cfg.custom_domains.append(normalize_domain(d)); cfg.save()
        elif act == 1 and cfg.custom_domains:
            i = ui.menu("Удалить какой домен?", cfg.custom_domains)
            if i is not None: cfg.custom_domains.pop(i); cfg.save()
        else: return

def _presets_screen(ui: UI, cfg: AppConfig):
    while True:
        names = [p["name"] for p in cfg.presets] + ["＋ Новый пресет из текущего выбора сервисов/доменов", "Назад"]
        i = ui.menu("Пресеты тестирования", names)
        if i is None or i == len(names) - 1: return
        if i == len(names) - 2:
            name = ui.text_input("Название пресета:")
            if name:
                cfg.presets.append({"name": name, "services": list(cfg.selected_services),
                                    "domains": list(cfg.custom_domains), "check_quic": False}); cfg.save()
            continue
        p = cfg.presets[i]
        act = ui.menu(f"Пресет «{p['name']}»", ["Использовать для теста", "Сделать текущим выбором", "Удалить", "Назад"])
        if act in (0, 1):
            cfg.selected_services = list(p.get("services", []))
            preset_domains = list(p.get("domains", []))
            # An entirely empty preset means "only custom domains" and keeps
            # the current custom list.  Other presets are exact selections.
            if cfg.selected_services or preset_domains:
                cfg.custom_domains = [normalize_domain(d) for d in preset_domains if normalize_domain(d)]
            cfg.save()
            if act == 0:
                _test_screen(ui, cfg, preset=p)
        elif act == 2:
            cfg.presets.pop(i); cfg.save()

def _settings_screen(ui: UI, cfg: AppConfig):
    while True:
        i = ui.menu("Настройки", [f"Стратегия: {cfg.strategy or '—'}", f"Интерфейс: {cfg.interface}",
                                  f"GameFilter TCP: {'вкл' if cfg.gamefiltertcp else 'выкл'}",
                                  f"GameFilter UDP: {'вкл' if cfg.gamefilterudp else 'выкл'}",
                                  f"Backend файрвола: {cfg.firewall_backend}",
                                  f"Параллельных проверок: {cfg.concurrency}",
                                  f"Режим ipset: {ipset_mode()} (Enter — сменить)",
                                  f"Версия nfqws при скачивании: {cfg.zapret_version}", "Назад"])
        if i is None or i == 8: cfg.save(); return
        if i == 0:
            names = list_strategies()
            if not names: ui.message("Стратегий нет", ["Сначала скачайте zapret-latest"]); continue
            j = ui.menu("Выберите стратегию", names)
            if j is not None: cfg.strategy = names[j]
        elif i == 1:
            import os
            names = ["any"] + sorted(os.listdir("/sys/class/net")) if __import__("pathlib").Path("/sys/class/net").exists() else ["any"]
            j = ui.menu("Интерфейс", names)
            if j is not None: cfg.interface = names[j]
        elif i == 2: cfg.gamefiltertcp = not cfg.gamefiltertcp
        elif i == 3: cfg.gamefilterudp = not cfg.gamefilterudp
        elif i == 4:
            j = ui.menu("Backend", ["auto", "nftables", "iptables"])
            if j is not None: cfg.firewall_backend = ["auto", "nftables", "iptables"][j]
        elif i == 5:
            v = ui.text_input("Сколько доменов проверять одновременно (1-64):", str(cfg.concurrency))
            if v and v.isdigit(): cfg.concurrency = min(64, max(1, int(v)))
        elif i == 6: cycle_ipset_mode()
        elif i == 7:
            j = ui.menu("Версия nfqws", ["latest (последняя)", "v72.9 (рекомендованная)", "Ввести тег вручную…"])
            if j == 0: cfg.zapret_version = "latest"
            elif j == 1: cfg.zapret_version = "v72.9"
            elif j == 2:
                v = ui.text_input("Тег zapret, например v72.9:", cfg.zapret_version)
                if v: cfg.zapret_version = v
        cfg.save()

def _check_screen(ui: UI, cfg: AppConfig):
    domains = cfg.domains_for()
    if not domains: ui.message("Нет доменов", ["Отметьте сервисы или добавьте свои домены"]); return
    ui.draw("Проверка доменов", [f"Проверяю {len(domains)} доменов параллельно (asyncio)…"], -1, "")
    results = asyncio.run(check_domains(domains, timeout=cfg.timeout, concurrency=cfg.concurrency))
    ui.message("Результаты проверки", [f"{r.mark} {r.domain}  HTTP {r.status or '—'} {r.error}" for r in results])

def _test_screen(ui: UI, cfg: AppConfig, preset=None):
    p = preset or {}
    domains = cfg.domains_for_preset(p) if p else cfg.domains_for()
    if not domains: ui.message("Нет доменов для теста", ["Выберите сервисы/домены в меню"]); return
    lines = ["Тестирую стратегии… домены внутри стратегии — параллельно (asyncio)"]
    ui.draw("Автоподбор стратегий", lines, -1, "Ctrl+C в терминале — прервать")
    def progress(i, total, name): lines[0] = f"[{i}/{total}] {name}"; ui.draw("Автоподбор стратегий", lines, -1, "")
    results = asyncio.run(test_strategies(cfg, domains, check_quic=bool(p.get("check_quic")), progress=progress))
    path = save_results(results, p.get("name", ""))
    out = [f"{'✓ РАБОТАЕТ' if r.works else '✗ ' + r.strategy}  (+{len(r.passed)}/-{len(r.failed)})" if not r.works else f"✓ РАБОТАЕТ: {r.strategy}" for r in results]
    ui.message(f"Готово. Результаты: {path}", out or ["Стратегий не найдено"])
    working = [r.strategy for r in results if r.works]
    if working and ui.confirm(f"Применить рабочую стратегию {working[0]}?"):
        cfg.strategy = working[0]; cfg.save()

def _service_screen(ui: UI, cfg: AppConfig):
    i = ui.menu(f"Системный сервис ({services.service_status()})",
                ["Установить и запустить", "Старт", "Стоп", "Перезапуск", "Удалить", "Ярлык в меню приложений", "Работа без пароля (sudoers)", "Назад"])
    if i == 0: ui.message("Сервис", [f"Установлен ({services.install_service()})"])
    elif i in (1, 2, 3):
        result = services.service_action(["start", "stop", "restart"][i - 1])
        if getattr(result, "returncode", 0):
            raise RuntimeError(getattr(result, "stderr", "") or "Команда сервиса не выполнена")
        ui.message("Сервис", ["Команда выполнена"])
    elif i == 4:
        result = services.remove_service()
        if getattr(result, "returncode", 0):
            raise RuntimeError(getattr(result, "stderr", "") or "Не удалось удалить сервис")
        ui.message("Сервис", ["Удалён"])
    elif i == 5: ui.message("Ярлык создан", [str(services.desktop_install())])
    elif i == 6: ui.message("sudoers", [str(services.setup_permissions())])
