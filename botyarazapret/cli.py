"""CLI поверх тех же механизмов, что и curses-TUI. Без аргументов — TUI.

Команды download-deps больше НЕТ: при первом запуске приложение само
предлагает скачать zapret-latest (см. ensure_deps).
"""
from __future__ import annotations
import argparse, asyncio, sys
from . import downloader, services
from .checker import check_domains
from .config import SERVICES, AppConfig, normalize_domain
from .paths import PATHS
from .runner import ZapretRunner
from .strategy import list_strategies, normalize_strategy
from .tester import save_results, test_strategies

def ensure_deps(cfg: AppConfig) -> bool:
    """Первый запуск: сразу предлагаем скачать zapret-latest, без лишних команд."""
    if downloader.deps_present():
        return True
    answer = "y"
    if sys.stdin.isatty():
        answer = input("nfqws и стратегии не найдены. Скачать zapret-latest сейчас? [Y/n]: ").strip().lower()
    if answer not in ("", "y", "yes", "д"):
        print("Без зависимостей запуск невозможен. Запустите ещё раз и согласитесь на скачивание.")
        return False
    print("Скачиваю zapret-latest (nfqws + стратегии Flowseal)…")
    downloader.download_all(cfg.zapret_version, cfg.strategies_rev,
                              lambda label, d, t: print(f"\r{label}: {d // 1024} КБ", end="", flush=True))
    print(f"\nГотово. Конфиг: {PATHS.config_file}  Данные: {PATHS.data_dir}")
    return True

def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="zapret", description="zapret Discord/YouTube на Python (curses + asyncio)")
    sub = p.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="запустить в foreground (Ctrl+C — стоп)")
    r.add_argument("-s", "--strategy"); r.add_argument("-i", "--interface", default="any")
    r.add_argument("-fb", "--firewall-backend", default=""); r.add_argument("-gt", action="store_true"); r.add_argument("-gu", action="store_true")
    sub.add_parser("daemon", help="то же, что run (вызывается системным сервисом)")
    sub.add_parser("kill", help="остановить nfqws и очистить файрвол")
    c = sub.add_parser("config"); c.add_argument("action", choices=["show", "set", "path"]); c.add_argument("values", nargs="*")
    c.add_argument("-gt", action="store_true"); c.add_argument("-gu", action="store_true"); c.add_argument("-i", "--interface", default="any"); c.add_argument("-fb", "--firewall-backend", default="auto")
    s = sub.add_parser("strategy"); s.add_argument("action", choices=["list"])
    sv = sub.add_parser("service"); sv.add_argument("action", choices=["install", "remove", "start", "stop", "restart", "status"])
    d = sub.add_parser("desktop"); d.add_argument("action", choices=["install", "remove"])
    pm = sub.add_parser("setup-permissions"); pm.add_argument("action", nargs="?", choices=["status", "remove"], default="")
    ck = sub.add_parser("check", help="параллельная (asyncio) проверка доменов без стратегии")
    ck.add_argument("domains", nargs="*"); ck.add_argument("--quic", action="store_true")
    t = sub.add_parser("test", help="автоподбор стратегий по текущему пресету/выбору")
    t.add_argument("--preset", default=""); t.add_argument("--quic", action="store_true"); t.add_argument("--domains", nargs="*")
    pr = sub.add_parser("presets"); pr.add_argument("action", choices=["list"])
    dl = sub.add_parser("download", help="перекачать zapret-latest (только для обновления; при первом запуске качается само)")
    dl.add_argument("-z", "--zapret-version", default="", help="latest, v72.9 (рекомендованная) или любой тег")
    dl.add_argument("-s", "--strat-version", default="", help="коммит/тег стратегий Flowseal")
    dl.add_argument("--default", action="store_true", help="рекомендованные версии (v72.9 + закреплённый коммит)")
    dl.add_argument("--versions", action="store_true", help="показать доступные версии и выйти")
    args = p.parse_args(argv)
    cfg = AppConfig.load(); PATHS.ensure()
    if args.cmd is None:
        from .tui import run_tui; run_tui(); return 0
    if args.cmd == "download":
        if args.versions:
            print("nfqws:", ", ".join(downloader.list_zapret_versions()))
            print("стратегии:", ", ".join(downloader.list_strategy_versions())); return 0
        from .constants import STRATEGIES_REV, ZAPRET_RECOMMENDED_VERSION
        version = ZAPRET_RECOMMENDED_VERSION if args.default else (args.zapret_version or cfg.zapret_version)
        rev = STRATEGIES_REV if args.default else (args.strat_version or cfg.strategies_rev)
        downloader.download_all(version, rev); print("Готово"); return 0
    if args.cmd == "strategy":
        print("\n".join(list_strategies())); return 0
    if args.cmd == "config":
        if args.action == "path": print(PATHS.config_file)
        elif args.action == "show": print(PATHS.config_file.read_text() if PATHS.config_file.exists() else "конфига ещё нет, он создастся при первом запуске")
        else:
            name = normalize_strategy(args.values[0]) if args.values else None
            if not name: print("Несуществующая стратегия"); return 1
            cfg.strategy, cfg.interface, cfg.gamefiltertcp, cfg.gamefilterudp, cfg.firewall_backend = name, args.interface, args.gt, args.gu, args.firewall_backend
            cfg.save(); print(f"Сохранено в {PATHS.config_file}: {cfg.strategy}")
        return 0
    if args.cmd == "presets":
        for preset in cfg.presets: print(f"{preset['name']}: сервисы={preset.get('services')} домены={preset.get('domains')} quic={preset.get('check_quic')}")
        return 0
    if args.cmd == "kill":
        ZapretRunner(cfg).stop(); print("Остановлено"); return 0
    if args.cmd == "service":
        print(services.service_status() if args.action == "status" else (services.install_service() if args.action == "install" else services.service_action(args.action) and "ok"))
        return 0
    if args.cmd == "desktop":
        if args.action == "install": print(services.desktop_install())
        else:
            from pathlib import Path as _P
            f = services.desktop_install.__wrapped__ if False else None
            target = _P.home() / ".local/share/applications/zapret-discord-youtube.desktop"
            target.unlink(missing_ok=True); print("Ярлык удалён")
        return 0
    if args.cmd == "setup-permissions":
        print(services.permissions_status() if args.action == "status"
              else services.remove_permissions() if args.action == "remove"
              else services.setup_permissions()); return 0
    if args.cmd == "check":
        domains = [normalize_domain(d) for d in args.domains] or cfg.domains_for()
        for r in asyncio.run(check_domains(domains, timeout=cfg.timeout, concurrency=cfg.concurrency, check_quic=args.quic)):
            print(f"{r.mark} [{r.proto}] {r.domain} HTTP {r.status or '—'} {r.error}")
        return 0
    if args.cmd in ("run", "daemon"):
        if not ensure_deps(cfg): return 1
        if getattr(args, "strategy", None):
            cfg.strategy = normalize_strategy(args.strategy) or args.strategy
            cfg.interface, cfg.gamefiltertcp, cfg.gamefilterudp = args.interface, args.gt, args.gu
            if args.firewall_backend: cfg.firewall_backend = args.firewall_backend
            cfg.save()
        runner = ZapretRunner(cfg); runner.start()
        print("zapret запущен. Ctrl+C — остановить…")
        try:
            import time
            while True: time.sleep(3600)
        except KeyboardInterrupt:
            runner.stop(); print("\nОстановлено")
        return 0
    if args.cmd == "test":
        if not ensure_deps(cfg): return 1
        preset = next((x for x in cfg.presets if x["name"] == args.preset), {})
        domains = args.domains or cfg.domains_for(preset.get("services") if preset else None)
        results = asyncio.run(test_strategies(cfg, domains, check_quic=args.quic or bool(preset.get("check_quic")),
                              progress=lambda i, n, name: print(f"[{i}/{n}] {name}")))
        for r in results: print(("✓ " if r.works else "✗ ") + r.strategy + (f" ({r.error})" if r.error else ""))
        print("Результаты:", save_results(results, args.preset))
        return 0
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
