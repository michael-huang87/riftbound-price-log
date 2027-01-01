import importlib, json, unittest, urllib.error
from unittest import mock

price_log = importlib.import_module("price-log")
AHRI = {"idProduct": 916878, "trend": 0, "trend-foil": 965.69}


class RegionalTests(unittest.TestCase):
    def test_converts_listed_products_and_skips_empty_trends(self):
        guides = [AHRI, {"idProduct": 862272, "trend": 40.0, "trend-foil": None}, {"idProduct": 917606, "trend": None},
                  {"idProduct": 1, "trend": 5}]
        self.assertEqual(price_log.convert(guides, 1.1),
                         {"-916878": {"Foil": {"market": 1062.26}}, "-862272": {"Normal": {"market": 44.0}}})

    def test_keeps_the_last_days_when_cardmarket_is_down(self):
        last = {"-916878": {"Foil": {"market": 1}}, "653101": {"Foil": {"market": 2}}}

        def get(url):
            if url == "https://x/days/2026-12-31.json":
                return json.dumps(last)
            raise urllib.error.URLError("down")

        with mock.patch.object(price_log, "get", get), mock.patch("builtins.print"):
            self.assertEqual(price_log.regional("https://x/", ["2026-12-31", "2026-12-30"]), {"-916878": last["-916878"]})
            self.assertEqual(price_log.regional("https://x/", []), {})


if __name__ == "__main__":
    unittest.main()
