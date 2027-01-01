import asyncio
import http.server
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from botyarazapret import cli
from botyarazapret.checker import _check_quic, check_domains_sync
from botyarazapret.config import AppConfig, SERVICES, normalize_domain
from botyarazapret.services import (
    DOAS_BEGIN, DOAS_END, DOAS_LEGACY_COMMENT, _strip_doas_blocks,
    desktop_install, desktop_remove,
)
from botyarazapret.strategy import normalize_strategy, parse_bat_file, transliterate_filename
from botyarazapret.tester import StrategyResult


class StrategyRegressionTest(unittest.TestCase):
    def test_uppercase_cyrillic_is_transliterated(self):
        self.assertEqual(transliterate_filename("Общая (1).bat"), "obschaya_1.bat")
        self.assertEqual(transliterate_filename("ДИСКОРД (2).bat"), "diskord_2.bat")

    def test_strategy_query_accepts_original_spaced_name(self):
        self.assertEqual(normalize_strategy("general (SIMPLE FAKE)"), "general_SIMPLE_FAKE.bat")

    def test_disabled_gamefilter_keeps_final_udp_section(self):
        parsed = parse_bat_file(Path("custom-strategies/general_SIMPLE_FAKE.bat"))
        self.assertEqual(len(parsed.nfqws_params), 8)
        self.assertEqual(parsed.nfqws_params[-1][0], "--filter-udp=12")

    def test_custom_strategies_have_no_malformed_options(self):
        for path in Path("custom-strategies").glob("*.bat"):
            parsed = parse_bat_file(path)
            for section in parsed.nfqws_params:
                self.assertTrue(section[0].startswith("--filter-"), (path, section))
                self.assertNotIn("-", section)
                self.assertFalse(any(token.startswith("-ipset") for token in section), (path, section))

    def test_unquoted_windows_paths_keep_backslashes(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "windows.bat"
            path.write_text(
                "start \"zapret\" \"%BIN%winws.exe\" --wf-tcp=80 --wf-udp=443 ^\n"
                "--filter-tcp=80 --ipset=C:\\zapret\\bin\\fake.bin\n",
                encoding="utf-8",
            )
            parsed = parse_bat_file(path, repo_dir=Path(td))
            self.assertIn(r"--ipset=C:\zapret\bin\fake.bin", parsed.nfqws_params[0])

    def test_quoted_paths_and_trailing_batch_commands(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo with spaces"
            path = Path(td) / "strategy.bat"
            path.write_text(
                "@echo off\n"
                "start \"zapret\" \"%BIN%winws.exe\" --wf-tcp=80,%GameFilterTCP% --wf-udp=443,%GameFilterUDP% ^\n"
                "--filter-tcp=80 --hostlist=\"%LISTS%list general.txt\" --new ^\n"
                "--filter-udp=%GameFilterUDP% --ipset=\"%BIN%fake.bin\"\n"
                "@echo done\n",
                encoding="utf-8",
            )
            parsed = parse_bat_file(path, repo_dir=repo)
            self.assertEqual(len(parsed.nfqws_params), 2)
            self.assertEqual(parsed.nfqws_params[-1][0], "--filter-udp=12")
            self.assertIn(f"--hostlist={repo}/lists/list general.txt", parsed.nfqws_params[0])
            self.assertNotIn("@echo", " ".join(parsed.nfqws_params[-1]))


class CheckerRegressionTest(unittest.TestCase):
    def test_bad_targets_do_not_abort_gather(self):
        results = check_domains_sync(
            ["http://[::1]:1/", "example.com:bad"], timeout=0.1, concurrency=2, check_quic=True
        )
        self.assertEqual(len(results), 4)
        self.assertTrue(all(not result.ok for result in results))
        self.assertTrue(any(result.error == "ValueError" for result in results))

    def test_url_path_case_query_and_host_header_are_preserved(self):
        seen = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen["path"] = self.path
                seen["host"] = self.headers.get("Host")
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            target = f"http://127.0.0.1:{port}/Case?Q=AbC"
            result = check_domains_sync([target], timeout=2)[0]
            self.assertTrue(result.ok)
            self.assertEqual(result.proto, "tcp")
            self.assertEqual(seen["path"], "/Case?Q=AbC")
            self.assertEqual(seen["host"], f"127.0.0.1:{port}")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_unavailable_http3_is_skipped_not_failed(self):
        async def run():
            with patch("botyarazapret.checker._curl_has_http3", new=AsyncMock(return_value=False)):
                return await _check_quic("example.com", 0.1, asyncio.Semaphore(1))

        result = asyncio.run(run())
        self.assertTrue(result.skipped)
        self.assertFalse(result.ok)
        self.assertEqual(result.mark, "◌")
        strategy = StrategyResult("test", passed=["example.com"], skipped=["example.com (QUIC)"])
        self.assertTrue(strategy.works)

    def test_full_url_normalization_preserves_path_case(self):
        self.assertEqual(
            normalize_domain("HTTP://Example.COM:443/Case?Q=AbC"),
            "http://example.com:443/Case?Q=AbC",
        )
        self.assertEqual(normalize_domain("[::1]:1"), "[::1]:1")


class ConfigRegressionTest(unittest.TestCase):
    def test_non_object_json_falls_back_to_defaults(self):
        for raw in ("[]", "null", '"text"'):
            with tempfile.TemporaryDirectory() as td:
                path = Path(td) / "config.json"
                path.write_text(raw, encoding="utf-8")
                cfg = AppConfig.load(path)
                self.assertEqual(cfg.concurrency, 16)
                self.assertTrue(cfg.presets)

    def test_invalid_numeric_values_are_repaired(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.json"
            path.write_text('{"concurrency": "many", "timeout": -1}', encoding="utf-8")
            cfg = AppConfig.load(path)
            self.assertEqual(cfg.concurrency, 16)
            self.assertEqual(cfg.timeout, 5.0)

    def test_presets_do_not_inherit_unrelated_custom_domains(self):
        cfg = AppConfig(custom_domains=["current.example"], selected_services=["discord"])
        youtube = next(p for p in cfg.presets if p["name"] == "YouTube")
        self.assertEqual(cfg.domains_for_preset(youtube), SERVICES["youtube"]["domains"])
        only_custom = next(p for p in cfg.presets if p["name"] == "Только свои домены")
        self.assertEqual(cfg.domains_for_preset(only_custom), ["current.example"])
        custom = {"name": "custom", "services": ["discord"], "domains": ["own.example"]}
        self.assertEqual(
            cfg.domains_for_preset(custom),
            SERVICES["discord"]["domains"] + ["own.example"],
        )


class ServiceRegressionTest(unittest.TestCase):
    def test_desktop_remove_honors_xdg_data_home(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"XDG_DATA_HOME": td}):
            target = desktop_install()
            self.assertTrue(target.exists())
            self.assertEqual(desktop_remove(), target)
            self.assertFalse(target.exists())

    def test_doas_cleanup_preserves_unrelated_rules(self):
        text = (
            "permit nopass alice as root cmd /bin/ls\n"
            f"{DOAS_BEGIN}\n"
            "permit nopass alice as root cmd /path/nfqws\n"
            "permit nopass alice as root cmd /usr/bin/pkill args -x nfqws\n"
            f"{DOAS_END}\n"
            "permit nopass alice as root cmd /bin/echo\n"
        )
        cleaned = _strip_doas_blocks(text)
        self.assertIn("/bin/ls", cleaned)
        self.assertIn("/bin/echo", cleaned)
        self.assertNotIn(DOAS_BEGIN, cleaned)
        self.assertNotIn("nfqws", cleaned)

    def test_legacy_doas_cleanup_stops_at_unrelated_rule(self):
        text = (
            f"{DOAS_LEGACY_COMMENT}\n"
            "permit nopass alice as root cmd /usr/bin/pkill args -f nfqws\n"
            "permit nopass alice as root cmd /bin/ls\n"
        )
        cleaned = _strip_doas_blocks(text)
        self.assertNotIn("nfqws", cleaned)
        self.assertIn("/bin/ls", cleaned)


class CliRegressionTest(unittest.TestCase):
    def test_daemon_exit_is_reported_when_nfqws_exits(self):
        cfg = AppConfig(strategy="test.bat")
        with patch.object(cli.AppConfig, "load", return_value=cfg), \
             patch.object(cli.PATHS, "ensure"), \
             patch.object(cli, "ensure_deps", return_value=True), \
             patch.object(cli, "ZapretRunner") as runner_class:
            runner = runner_class.return_value
            runner.is_running.side_effect = [True, True, False]
            code = cli.main(["daemon"])
        self.assertEqual(code, 1)
        runner.start.assert_called_once_with()
        runner.stop.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
