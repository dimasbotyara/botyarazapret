"""Автоподбор стратегий (порт auto_tune.sh / auto_tune_youtube.sh).

Стратегии перебираются ПОСЛЕДОВАТЕЛЬНО (иначе nfqws/файрвол разных стратегий
конфликтуют), а вот домены внутри одной стратегии проверяются ПАРАЛЛЕЛЬНО
через asyncio — это и даёт ускорение против старого curl-по-одному.
Старый конфиг на время теста подменяется и потом восстанавливается.
"""
from __future__ import annotations
import asyncio, json
from dataclasses import dataclass, field
from datetime import datetime
from .checker import check_domains
from .config import AppConfig
from .paths import PATHS
from .runner import ZapretRunner
from .strategy import list_strategies

@dataclass
class StrategyResult:
    strategy: str
    passed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    error: str = ""
    skipped: list[str] = field(default_factory=list)
    @property
    def works(self) -> bool: return not self.failed and not self.error and bool(self.passed)

async def test_strategies(cfg: AppConfig, domains, *, check_quic=False, strategies=None,
                          progress=None, paths=PATHS) -> list[StrategyResult]:
    runner = ZapretRunner(cfg, paths)
    results: list[StrategyResult] = []
    names = list_strategies(paths) if strategies is None else list(strategies)
    try:
        for i, name in enumerate(names, 1):
            if progress:
                progress(i, len(names), name)
            res = StrategyResult(name)
            try:
                runner.start(name)
                await asyncio.sleep(cfg.settle_seconds)
                checks = await check_domains(domains, timeout=cfg.timeout,
                                              concurrency=cfg.concurrency, check_quic=check_quic)
                for c in checks:
                    label = c.domain if c.proto == "tcp" else f"{c.domain} (QUIC)"
                    if getattr(c, "skipped", False):
                        res.skipped.append(label)
                    else:
                        (res.passed if c.ok else res.failed).append(label)
            except Exception as e:
                res.error = str(e)
            finally:
                runner.stop()
            results.append(res)
    finally:
        runner.stop()
    results.sort(key=lambda r: (not r.works, -len(r.passed)))
    return results

def save_results(results, preset_name="", paths=PATHS) -> "object":
    paths.ensure()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = paths.results_dir / f"test-{stamp}.json"
    path.write_text(json.dumps({
        "date": datetime.now().isoformat(timespec="seconds"), "preset": preset_name,
        "working": [r.strategy for r in results if r.works],
        "results": [{"strategy": r.strategy, "works": r.works, "passed": r.passed,
                     "failed": r.failed, "skipped": getattr(r, "skipped", []), "error": r.error} for r in results],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
