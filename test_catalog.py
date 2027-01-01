import contextlib, io, json, os, tempfile, unittest, urllib.error
from unittest import mock

import catalog

KEY = "test-key-not-real"


def card(i, s="AAA"):
    return {"id": f"{s}-{i:03}/{i:03}", "publicCode": f"{s}-{i:03}/{i:03}", "collectorNumber": i, "setId": s,
            "name": f"Card {i} ", "subtitle": "", "description": "", "cardTypeIds": ["unit"], "rarityId": "common",
            "domainIds": ["fury"], "superTypeIds": [], "tagIds": [], "stats": {}, "flavorText": "",
            "media": [{"type": "image", "url": f"media/en/{s}{i}.png", "name": "card_image_mockup"}]}


def content(**sets):
    return {"data": {"game": "riftbound", "version": "1", "lastUpdated": "2026-12-01T00:00:00Z",
                     "sets": [{"id": s, "name": s, "longName": s.title(), "size": n,
                               "cards": [card(i, s) for i in range(1, n + 1)]} for s, n in sets.items()]},
            "metadata": {"version": "1", "language": "en"}}


class Response(io.BytesIO):
    status = 200
    headers = {"X-App-Rate-Limit": "20:1", "X-App-Rate-Limit-Count": "1:1", "X-Riot-Token": KEY}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


def load(path):
    with open(path) as f:
        return json.load(f)


def error(code, headers=None):
    return urllib.error.HTTPError("u", code, "x", headers or {}, None)


class NormalizeTests(unittest.TestCase):
    def test_keeps_only_app_fields(self):
        out = catalog.normalize(content(AAA=2, BBB=1))
        self.assertEqual(out["sets"], [{"id": "AAA", "name": "Aaa"}, {"id": "BBB", "name": "Bbb"}])
        self.assertEqual(out["cards"][0], {"id": "AAA-001/001", "set": "AAA", "number": 1, "name": "Card 1",
                                           "subtitle": "", "rarity": "common", "type": "unit", "domains": ["fury"],
                                           "supertypes": [], "tags": []})
        self.assertEqual(catalog.counts(out), {"AAA": 2, "BBB": 1})

    def test_rejects_partial_or_empty(self):
        short = content(AAA=3)
        short["data"]["sets"][0]["cards"].pop()
        broken = content(AAA=1)
        del broken["data"]["sets"][0]["cards"][0]["setId"]
        for bad in [content(), {"status": {"status_code": 403}}, content(AAA=0), short, broken]:
            with self.assertRaises((ValueError, KeyError)):
                catalog.normalize(bad)
        dupes = content(AAA=1)
        dupes["data"]["sets"][0]["cards"] *= 2
        with self.assertRaises(ValueError):
            catalog.normalize(dupes)


class GalleryTests(unittest.TestCase):
    def test_reads_each_cards_image_on_riots_cdn(self):
        data = {"props": {"pageProps": {"page": {"blades": [{"cards": {"items": [
            {"id": "rad-167-167", "collectorNumber": 167, "set": {}, "cardImage": {"url": "https://cmsassets.rgpub.io/a.png?x=1"}},
            {"id": "ogn-001-298", "collectorNumber": 1, "set": {}, "cardImage": {"url": "https://elsewhere.example/b.png"}},
            {"id": "ogn-002-298", "collectorNumber": 2, "set": {}},
        ]}}]}}}}
        html = f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></html>'
        self.assertEqual({i: catalog.image(c) for i, c in catalog.gallery(html).items()},
                         {"rad-167-167": "https://cmsassets.rgpub.io/a.png?x=1", "ogn-001-298": None, "ogn-002-298": None})
        self.assertEqual(catalog.gallery("<html></html>"), {})

    def test_names_only_translated_cards(self):
        english = {"ogn-066-298": {"name": "Ahri"}, "sfd-143-221": {"name": "Sivir"}}
        korean = {"ogn-066-298": {"name": " \uc544\ub9ac "}, "sfd-143-221": {"name": "Sivir"}, "new-1": {"name": "x"}}
        self.assertEqual(catalog.localized_names(english, {"ko": korean, "zh-Hans": {}}), {"ogn-066-298": {"ko": "\uc544\ub9ac"}})


class FetchTests(unittest.TestCase):
    def run_fetch(self, responses):
        calls, sleeps = [], []

        def opener(request, timeout):
            calls.append(request)
            r = responses.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            body = catalog.fetch(KEY, opener=opener, sleep=sleeps.append)
        return body, calls, sleeps, out.getvalue()

    def test_waits_out_429_and_backs_off_on_5xx(self):
        body, calls, sleeps, log = self.run_fetch(
            [error(429, {"Retry-After": "7"}), error(503), urllib.error.URLError(f"boom {KEY}"), Response(b"{}")])
        self.assertEqual(body, b"{}")
        self.assertEqual(sleeps, [7, 2, 4])
        self.assertEqual(calls[0].get_header("X-riot-token"), KEY)
        self.assertNotIn(KEY, log)
        self.assertIn("X-App-Rate-Limit-Count", log)

    def test_sends_no_key_when_given_none(self):
        seen = []
        with contextlib.redirect_stdout(io.StringIO()):
            catalog.fetch(None, "https://example.invalid", opener=lambda r, timeout: seen.append(r) or Response(b""))
        self.assertIsNone(seen[0].get_header("X-riot-token"))

    def test_fails_on_4xx_and_after_retries(self):
        with self.assertRaises(SystemExit):
            self.run_fetch([error(403)])
        with self.assertRaises(SystemExit):
            self.run_fetch([error(500)] * catalog.TRIES)


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def write(self, **sets):
        with open(os.path.join(self.dir, "catalog.json"), "w") as f:
            json.dump(catalog.normalize(content(**sets)), f)

    def publish(self, live, day="2026-12-10"):
        with mock.patch.object(catalog, "published", return_value=live), contextlib.redirect_stdout(io.StringIO()):
            catalog.publish(self.dir, "https://example.invalid", day)

    def live(self, day="2026-12-01", **sets):
        return {**catalog.normalize(content(**sets)), "published": day}

    def test_stamps_a_changed_card_list(self):
        self.write(AAA=10, BBB=1)
        self.publish(self.live(AAA=10))
        published = load(os.path.join(self.dir, "catalog.json"))
        self.assertEqual(published["published"], "2026-12-10")
        self.assertEqual(catalog.counts(published), {"AAA": 10, "BBB": 1})
        self.assertEqual(os.listdir(self.dir), ["catalog.json"])

    def test_first_publish(self):
        self.write(AAA=10)
        self.publish(None)
        self.assertEqual(load(os.path.join(self.dir, "catalog.json"))["published"], "2026-12-10")

    def test_refuses_a_sharp_drop(self):
        self.write(AAA=10, BBB=5)
        with self.assertRaises(SystemExit):
            self.publish(self.live(AAA=10, BBB=5, CCC=3))
        with self.assertRaises(SystemExit):
            self.publish(self.live(AAA=12, BBB=5))
        self.assertNotIn("published", load(os.path.join(self.dir, "catalog.json")))

    def test_skips_an_unchanged_card_list_even_when_riot_bumps_its_version(self):
        self.write(AAA=10)
        live = {**self.live(AAA=10), "version": "0", "updated": "2026-11-01T00:00:00Z"}
        self.publish(live)
        self.assertEqual(os.listdir(self.dir), [])


if __name__ == "__main__":
    unittest.main()
