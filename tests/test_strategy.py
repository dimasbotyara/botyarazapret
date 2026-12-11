import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from botyarazapret.strategy import list_strategies, normalize_strategy, parse_bat_file, transliterate_filename

class StrategyTest(unittest.TestCase):
    def test_custom_strategies_listed(self):
        self.assertIn("general_SIMPLE_FAKE.bat", list_strategies())
    def test_normalize(self):
        self.assertEqual(normalize_strategy("general_SIMPLE_FAKE"), "general_SIMPLE_FAKE.bat")
        self.assertEqual(normalize_strategy("SIMPLE_FAKE".lower().replace("simple_fake","general_simple_fake")), "general_SIMPLE_FAKE.bat")
    def test_parse_bat_mechanics(self):
        p = parse_bat_file(Path("custom-strategies/general_SIMPLE_FAKE.bat"))
        self.assertTrue(p.tcp_ports.startswith("80,443"))
        self.assertIn("443", p.udp_ports)
        self.assertGreaterEqual(len(p.nfqws_params), 5)
        self.assertTrue(all(s[0].startswith("--filter-") for s in p.nfqws_params))
        joined = " ".join(" ".join(s) for s in p.nfqws_params)
        self.assertNotIn("%BIN%", joined); self.assertNotIn("%LISTS%", joined); self.assertNotIn("%GameFilter", joined)
    def test_gamefilter_ports(self):
        p = parse_bat_file(Path("custom-strategies/general_SIMPLE_FAKE.bat"), gamefilter_tcp=True)
        self.assertIn("1024-65535", p.tcp_ports)
    def test_transliterate(self):
        self.assertEqual(transliterate_filename("общая (1).bat"), "obschaya_1.bat")
if __name__ == "__main__": unittest.main()
