#!/usr/bin/env python3
"""The Riftbound card catalog from Riot's content API, published as static JSON next to the price log.

  catalog.py build <dir>
      Fetches the catalog with the key in RIOT_API_KEY, and each card's image from Riot's card gallery, and writes them
      to <dir>/catalog.json, keeping only the fields the app reads, with each card's printed name in the languages of
      LOCALES. Exits non-zero, writing nothing, on an incomplete or empty response or a gallery with no cards.
  catalog.py publish <dir> <url>
      Compares the sets and cards in <dir>/catalog.json with the catalog published at <url>. Unchanged, it removes
      the file so upload.sh uploads nothing; changed, it stamps the UTC day as "published", the day the card list last
      changed. Exits non-zero when a set lost cards.
"""
import json, os, re, sys, time, urllib.error, urllib.request

URL = "https://americas.api.riotgames.com/riftbound/content/v1/contents?locale=en"
# The content API's media paths name no host; the gallery links each card's image on Riot's CDN.
GALLERY = "https://riftbound.leagueoflegends.com/{}/card-gallery/"
LOCALES = {"ko": "ko-kr", "zh-Hans": "zh-cn", "zh-Hant": "zh-tw"}  # the app's language codes, and the gallery's
IMAGE_HOST = "https://cmsassets.rgpub.io/"
USER_AGENT = "riftbound-price-log/1.0 (+https://github.com/michael-huang87/riftbound-price-log)"
TRIES = 5
DROP = 0.9  # a set publishing fewer than this share of the cards it had fails the run


def redact(text, key):
    return text.replace(key, "[redacted]") if key else text


def fetch(key, url=URL, opener=urllib.request.urlopen, sleep=time.sleep):
    """The response body, sending the key only when given one. Waits out a 429's Retry-After, backs off on 5xx and
    network errors, fails on anything else."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **({"X-Riot-Token": key} if key else {})})
    for attempt in range(TRIES):
        wait = 2 ** attempt
        try:
            with opener(request, timeout=60) as r:
                limits = {k: v for k, v in r.headers.items() if k.lower().startswith("x-") and "rate-limit" in k.lower()}
                print(f"GET {url} -> {r.status} {limits}")
                return r.read()
        except urllib.error.HTTPError as e:
            print(f"GET {url} -> {e.code}")
            if e.code == 429:
                wait = int(e.headers.get("Retry-After") or wait)
            elif e.code < 500:
                sys.exit(f"Riot returned {e.code}")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            print(redact(f"GET {url} failed: {e}", key))
        if attempt + 1 < TRIES:
            sleep(wait)
    sys.exit(f"Riot did not answer after {TRIES} tries")


def normalize(content):
    """Sets and cards as the app reads them. Raises ValueError on a response missing sets, cards or their keys, or with
    fewer cards in a set than the set's size."""
    data = content["data"]
    if not data.get("sets"):
        raise ValueError("no sets")
    out = {"version": str(data["version"]), "updated": data["lastUpdated"], "sets": [], "cards": []}
    for s in data["sets"]:
        if len(s.get("cards") or []) < max(int(s["size"]), 1):
            raise ValueError(f"set {s['id']} has {len(s.get('cards') or [])} cards, fewer than its size {s['size']}")
        out["sets"].append({"id": s["id"], "name": s["longName"]})
        for c in s["cards"]:
            out["cards"].append({
                "id": c["id"], "set": c["setId"], "number": int(c["collectorNumber"]),
                "name": c["name"].strip(), "subtitle": c["subtitle"].strip(), "rarity": c["rarityId"] or None,
                "type": (c["cardTypeIds"] or [None])[0], "domains": c["domainIds"], "supertypes": c["superTypeIds"],
                "tags": c["tagIds"],
            })
    if len({c["id"] for c in out["cards"]}) != len(out["cards"]):
        raise ValueError("duplicate card ids")
    return out


def gallery(html):
    """The gallery page's cards by its own id: the printed code lowercased, "/" and "*" spelled out ("RAD-167/167" is
    "rad-167-167", "OGN-310*/298" "ogn-310-star-298")."""
    match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    cards = {}

    def walk(o):
        if isinstance(o, dict):
            if "collectorNumber" in o and isinstance(o.get("id"), str):
                cards[o["id"]] = o
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    if match:
        walk(json.loads(match.group(1)))
    return cards


def image(card):
    """The card's image URL, if it is on Riot's CDN."""
    url = str((card.get("cardImage") or {}).get("url", ""))
    return url if url.startswith(IMAGE_HOST) else None


def localized_names(english, galleries):
    """Each card's name by language, by gallery id. A card Riot has not translated shows its English name there, and is
    left out."""
    names = {}
    for language, cards in galleries.items():
        for i, card in cards.items():
            name = (card.get("name") or "").strip()
            if name and i in english and name != (english[i].get("name") or "").strip():
                names.setdefault(i, {})[language] = name
    return names


def counts(catalog):
    by_set = {}
    for c in catalog["cards"]:
        by_set[c["set"]] = by_set.get(c["set"], 0) + 1
    return dict(sorted(by_set.items()))


def dropped(old, new):
    """Sets that lost more than 1 - DROP of their cards, or vanished."""
    return {s: (n, new.get(s, 0)) for s, n in old.items() if new.get(s, 0) < n * DROP}


def build(out):
    key = os.environ.get("RIOT_API_KEY") or sys.exit("RIOT_API_KEY is not set")
    try:
        catalog = normalize(json.loads(fetch(key)))
    except (ValueError, KeyError, TypeError) as e:
        sys.exit(f"incomplete catalog, not writing it: {e!r}")
    english = gallery(fetch(None, GALLERY.format("en-us")).decode())
    galleries = {language: gallery(fetch(None, GALLERY.format(locale)).decode()) for language, locale in LOCALES.items()}
    if not any(map(image, english.values())) or not all(galleries.values()):
        sys.exit("a card gallery came back empty, not writing the catalog")
    names = localized_names(english, galleries)
    for c in catalog["cards"]:
        i = c["id"].lower().replace("*", "-star").replace("/", "-")
        c["image"] = image(english.get(i, {}))
        if i in names:
            c["names"] = names[i]
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "catalog.json"), "w") as f:
        json.dump(catalog, f, sort_keys=True, separators=(",", ":"))
    print(f"version {catalog['version']}: {len(catalog['cards'])} cards in {len(catalog['sets'])} sets, "
          f"{sum(c['image'] is not None for c in catalog['cards'])} with an image, names "
          f"{ {n: sum(n in c.get('names', {}) for c in catalog['cards']) for n in LOCALES} }")
    for s, n in counts(catalog).items():
        print(f"  {s}: {n}")


def published(url):
    """The catalog at <url>, or None for a bucket with no catalog yet. The query string skips a cached copy."""
    request = urllib.request.Request(f"{url.rstrip('/')}/catalog.json?{int(time.time())}", headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def card_list(catalog):
    """What publishing compares: Riot bumps its version and timestamp without changing any card."""
    return catalog["sets"], catalog["cards"]


def publish(out, url, day=None):
    path = os.path.join(out, "catalog.json")
    with open(path) as f:
        catalog = json.load(f)
    live = published(url)
    if live and card_list(live) == card_list(catalog):
        print(f"card list unchanged since {live.get('published')}, skipping")
        os.remove(path)
        return
    if live and (lost := dropped(counts(live), counts(catalog))):
        sys.exit(f"not publishing, sets lost cards (was, now): {lost}")
    catalog["published"] = day or time.strftime("%Y-%m-%d", time.gmtime())
    with open(path, "w") as f:
        json.dump(catalog, f, sort_keys=True, separators=(",", ":"))
    print(f"card list changed, publishing it as of {catalog['published']}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["build"] and len(sys.argv) == 3:
        build(sys.argv[2])
    elif sys.argv[1:2] == ["publish"] and len(sys.argv) == 4:
        publish(*sys.argv[2:])
    else:
        sys.exit(__doc__)
