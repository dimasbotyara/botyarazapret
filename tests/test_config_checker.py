import http.server, os, sys, tempfile, threading, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

class ConfigTest(unittest.TestCase):
    def test_config_roundtrip_in_xdg_dir(self):
        import importlib
        import botyarazapret.paths as paths_mod
        import botyarazapret.config as cfg_mod
        previous = os.environ.get("BOTYARAZAPRET_CONFIG_HOME")
        with tempfile.TemporaryDirectory() as td:
            try:
                os.environ["BOTYARAZAPRET_CONFIG_HOME"] = td
                importlib.reload(paths_mod)
                cfg_mod.PATHS = paths_mod.Paths()
                cfg = cfg_mod.AppConfig(strategy="general.bat", custom_domains=["Example.COM/path"])
                cfg.save(cfg_mod.PATHS.config_file)
                loaded = cfg_mod.AppConfig.load(cfg_mod.PATHS.config_file)
                self.assertEqual(loaded.strategy, "general.bat")
                self.assertIn("youtube.com", " ".join(loaded.domains_for(["youtube"])))
                self.assertTrue(loaded.presets)  # встроенные пресеты на месте
            finally:
                if previous is None:
                    os.environ.pop("BOTYARAZAPRET_CONFIG_HOME", None)
                else:
                    os.environ["BOTYARAZAPRET_CONFIG_HOME"] = previous
                importlib.reload(paths_mod)
                cfg_mod.PATHS = paths_mod.Paths()

class CheckerTest(unittest.TestCase):
    def test_domains_checked_in_parallel(self):
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
            def log_message(self, *a): pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        from botyarazapret.checker import check_domains_sync
        urls = [f"http://127.0.0.1:{port}/" for _ in range(8)]
        try:
            results = check_domains_sync(urls, timeout=3, concurrency=8)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(len(results), 8); self.assertTrue(all(r.ok for r in results))
    def test_bad_domain_fails_fast(self):
        from botyarazapret.checker import check_domains_sync
        r = check_domains_sync(["http://127.0.0.1:1/"], timeout=1)
        self.assertFalse(r[0].ok)
if __name__ == "__main__": unittest.main()

class IpsetTest(unittest.TestCase):
    def test_ipset_cycle(self):
        from botyarazapret.runner import cycle_ipset_mode, ipset_mode
        from botyarazapret.paths import Paths
        with tempfile.TemporaryDirectory() as td:
            paths = Paths(); paths.repo_dir = Path(td) / "zapret-latest"
            (paths.repo_dir / "lists").mkdir(parents=True)
            (paths.repo_dir / "lists" / "ipset-all.txt").write_text("1.2.3.0/24\n")
            self.assertIn("Loaded", ipset_mode(paths))
            cycle_ipset_mode(paths); self.assertIn("None", ipset_mode(paths))
            cycle_ipset_mode(paths); self.assertIn("Any", ipset_mode(paths))
            cycle_ipset_mode(paths); self.assertIn("Loaded", ipset_mode(paths))

class PermissionsTest(unittest.TestCase):
    def test_rules_cover_old_set(self):
        from botyarazapret.services import permissions_rules
        sudoers, doas = permissions_rules("alice")
        joined = "\n".join(sudoers + doas)
        for needle in ("nft", "iptables", "ip6tables", "nfqws", "pkill"):
            self.assertIn(needle, joined)
        self.assertTrue(all(x.startswith("alice ") or x.startswith("permit nopass alice") for x in sudoers + doas))

class SudoersPathTest(unittest.TestCase):
    def test_sudoers_file_name(self):
        from botyarazapret.services import LEGACY_SUDOERS_FILE, SUDOERS_FILE
        self.assertEqual(SUDOERS_FILE, "/etc/sudoers.d/botyarazapret")
        self.assertEqual(LEGACY_SUDOERS_FILE, "/etc/sudoers.d/zapret")
