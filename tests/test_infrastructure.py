import io
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from botyarazapret import downloader, firewall
from botyarazapret.config import AppConfig
from botyarazapret.paths import Paths
from botyarazapret.runner import ZapretRunner, stop_nfqws
from botyarazapret.strategy import ParsedStrategy


class FirewallRegressionTest(unittest.TestCase):
    def test_nft_interface_is_separate_argv_tokens(self):
        calls = []

        def fake_run(cmd, check=False):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with patch.object(firewall.NftablesBackend, "clear", lambda self: None), \
             patch.object(firewall, "run", side_effect=fake_run):
            firewall.NftablesBackend().setup("80,443", "443", "eth0")
        rules = [call for call in calls if call[:3] == ["nft", "add", "rule"]]
        self.assertTrue(rules)
        self.assertTrue(any("oifname" in call and call[call.index("oifname") + 1] == "eth0" for call in rules))
        self.assertFalse(any(isinstance(token, str) and token.startswith("oifname ") for call in calls for token in call))

    def test_iptables_reply_uses_input_interface(self):
        calls = []

        def fake_run(cmd, check=False):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        backend = firewall.IptablesBackend()
        with patch.object(backend, "_commands", return_value=["iptables"]), \
             patch.object(backend, "_clear_one", lambda cmd: None), \
             patch.object(firewall, "run", side_effect=fake_run):
            backend.setup("80,443", "443", "eth0")
        reply = [call for call in calls if "reply" in call and "-A" in call and "--sports" in call]
        self.assertEqual(len(reply), 1)
        self.assertEqual(reply[0][reply[0].index("-i") + 1], "eth0")
        self.assertNotIn("-o", reply[0])

    def test_iptables_does_not_require_ip6tables(self):
        with patch.object(firewall.shutil, "which", side_effect=lambda name: "/sbin/iptables" if name == "iptables" else None):
            self.assertTrue(firewall.IptablesBackend.available())


class RunnerRegressionTest(unittest.TestCase):
    def test_pidfile_stops_only_matching_process(self):
        with tempfile.TemporaryDirectory() as td:
            pidfile = Path(td) / "nfqws.pid"
            pidfile.write_text("123\n", encoding="ascii")
            with patch("botyarazapret.runner._is_nfqws_pid", return_value=True), \
                 patch("botyarazapret.runner._signal_pid") as signal_pid, \
                 patch("botyarazapret.runner.subprocess.run") as subprocess_run:
                stop_nfqws(pidfile)
            signal_pid.assert_called_once_with(123)
            subprocess_run.assert_not_called()
            self.assertFalse(pidfile.exists())

    def test_stale_pidfile_never_signals_unrelated_pid(self):
        with tempfile.TemporaryDirectory() as td:
            pidfile = Path(td) / "nfqws.pid"
            pidfile.write_text("123\n", encoding="ascii")
            with patch("botyarazapret.runner._is_nfqws_pid", return_value=False), \
                 patch("botyarazapret.runner._signal_pid") as signal_pid, \
                 patch("botyarazapret.runner.subprocess.run") as subprocess_run:
                stop_nfqws(pidfile)
            signal_pid.assert_not_called()
            command = subprocess_run.call_args.args[0]
            self.assertIn("-x", command)
            self.assertNotIn("-f", command)

    def test_start_passes_pidfile_to_nfqws(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            custom = root / "custom"
            custom.mkdir()
            (custom / "test.bat").write_text("strategy", encoding="utf-8")
            paths = SimpleNamespace(
                data_dir=root / "data", repo_dir=root / "repo", nfqws=root / "data" / "nfqws",
                pid_file=root / "data" / "nfqws.pid", custom_strategies_dir=custom,
            )
            paths.nfqws.parent.mkdir(parents=True)
            paths.nfqws.write_bytes(b"binary")
            backend = SimpleNamespace(setup=lambda *args: None, clear=lambda: None)
            calls = []

            def fake_run(cmd, check=False):
                calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, "", "")

            cfg = AppConfig(strategy="test.bat")
            with patch.object(ZapretRunner, "stop", lambda self: None), \
                 patch("botyarazapret.runner.parse_bat_file", return_value=ParsedStrategy("80", "443", [["--filter-tcp=80"]])), \
                 patch("botyarazapret.runner.firewall.get_backend", return_value=backend), \
                 patch("botyarazapret.runner.firewall.run", side_effect=fake_run), \
                 patch("botyarazapret.runner.time.sleep", return_value=None):
                ZapretRunner(cfg, paths).start()
            self.assertEqual(len(calls), 1)
            self.assertIn(f"--pidfile={paths.pid_file}", calls[0])


class DownloaderRegressionTest(unittest.TestCase):
    @staticmethod
    def _tar_bytes(files):
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode="w:gz") as tar:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = 0o644
                tar.addfile(info, io.BytesIO(data))
        return output.getvalue()

    def test_extracts_regular_files_and_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as td:
            destination = Path(td) / "out"
            blob = self._tar_bytes({"root/general.bat": b"strategy", "root/lists/list.txt": b"list"})
            downloader._extract_strategies(blob, destination)
            self.assertEqual((destination / "general.bat").read_bytes(), b"strategy")
            self.assertEqual((destination / "lists" / "list.txt").read_bytes(), b"list")
            unsafe = self._tar_bytes({"root/../escape.txt": b"bad"})
            with self.assertRaises(ValueError):
                downloader._extract_strategies(unsafe, destination)
            self.assertFalse((Path(td) / "escape.txt").exists())

    def test_successful_download_replaces_tree_and_transliterates_names(self):
        with tempfile.TemporaryDirectory() as td:
            paths = Paths()
            paths.config_dir = Path(td) / "config"
            paths.data_dir = Path(td) / "data"
            paths.config_file = paths.config_dir / "config.json"
            paths.repo_dir = paths.data_dir / "zapret-latest"
            paths.nfqws = paths.data_dir / "nfqws"
            paths.pid_file = paths.data_dir / "nfqws.pid"
            paths.user_lists_dir = paths.data_dir / "user-lists"
            paths.results_dir = paths.data_dir / "results"
            paths.ensure()
            paths.repo_dir.mkdir(parents=True)
            (paths.repo_dir / "old.bat").write_text("old", encoding="utf-8")
            nfqws_archive = self._tar_bytes({"root/binaries/linux-x86_64/nfqws": b"new-binary"})
            strategies_archive = self._tar_bytes({
                "root/Общая (1).bat": b"strategy",
                "root/lists/list-general.txt": b"list",
            })

            def fake_get(url, progress=None, label="", attempts=3):
                return nfqws_archive if "bol-van" in url else strategies_archive

            with patch.object(downloader, "_get", side_effect=fake_get), \
                 patch.object(downloader, "detect_platform", return_value="linux-x86_64"):
                downloader.download_all("v1", "rev", paths=paths)
            self.assertEqual(paths.nfqws.read_bytes(), b"new-binary")
            self.assertTrue(os.access(paths.nfqws, os.X_OK))
            self.assertTrue((paths.repo_dir / "obschaya_1.bat").is_file())
            self.assertFalse((paths.repo_dir / "old.bat").exists())
            self.assertTrue(downloader.deps_present(paths))

    def test_failed_strategy_download_preserves_existing_installation(self):
        with tempfile.TemporaryDirectory() as td:
            paths = Paths()
            paths.config_dir = Path(td) / "config"
            paths.data_dir = Path(td) / "data"
            paths.config_file = paths.config_dir / "config.json"
            paths.repo_dir = paths.data_dir / "zapret-latest"
            paths.nfqws = paths.data_dir / "nfqws"
            paths.pid_file = paths.data_dir / "nfqws.pid"
            paths.user_lists_dir = paths.data_dir / "user-lists"
            paths.results_dir = paths.data_dir / "results"
            paths.ensure()
            paths.repo_dir.mkdir(parents=True)
            (paths.repo_dir / "old.bat").write_text("old", encoding="utf-8")
            paths.nfqws.write_bytes(b"old-binary")
            nfqws_archive = self._tar_bytes({"root/binaries/linux-x86_64/nfqws": b"new-binary"})

            def fake_get(url, progress=None, label="", attempts=3):
                if "bol-van" in url:
                    return nfqws_archive
                raise RuntimeError("strategy download failed")

            with patch.object(downloader, "_get", side_effect=fake_get), \
                 patch.object(downloader, "detect_platform", return_value="linux-x86_64"):
                with self.assertRaises(RuntimeError):
                    downloader.download_all("v1", paths=paths)
            self.assertEqual((paths.repo_dir / "old.bat").read_text(encoding="utf-8"), "old")
            self.assertEqual(paths.nfqws.read_bytes(), b"old-binary")


if __name__ == "__main__":
    unittest.main()
