#!/usr/bin/env python3
"""The Riftbound card catalog from Riot's content API, published as static JSON next to the price log.

  catalog.py build <dir>
      Fetches the catalog with the key in RIOT_API_KEY and writes it to <dir>/catalog.json, keeping only the fields
      the app reads. Exits non-zero, writing nothing, on an incomplete or empty response.
  catalog.py publish <dir> <url>
      Checks <dir>/catalog.json against the catalog published at <url>, then lays it out for upload.sh as
      catalog/<hash>.json and the pointer catalog.json naming it. Writes nothing when <url> already has it, and exits
      non-zero when a set lost cards.
"""
import hashlib, json, os, re, shutil, sys, time, urllib.error, urllib.request

URL = "https://americas.api.riotgames.com/riftbound/content/v1/contents?locale=en"
USER_AGENT = "riftbound-price-log/1.0 (+https://github.com/michael-huang87/riftbound-price-log)"
TRIES = 5
DROP = 0.9  # a set publishing fewer than this share of the cards it had fails the run


def redact(text, key):
    return text.replace(key, "[redacted]") if key else text


def fetch(key, url=URL, opener=urllib.request.urlopen, sleep=time.sleep):
    """The response body. Waits out a 429's Retry-After, backs off on 5xx and network errors, fails on anything else."""
    request = urllib.request.Request(url, headers={"X-Riot-Token": key, "User-Agent": USER_AGENT})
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
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "catalog.json"), "w") as f:
        json.dump(catalog, f, sort_keys=True, separators=(",", ":"))
    print(f"version {catalog['version']}: {len(catalog['cards'])} cards in {len(catalog['sets'])} sets")
    for s, n in counts(catalog).items():
        print(f"  {s}: {n}")


def published(url):
    """The pointer at <url>, or None for a bucket with no catalog yet. The query string skips a cached copy."""
    request = urllib.request.Request(f"{url.rstrip('/')}/catalog.json?{int(time.time())}", headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def publish(out, url):
    with open(os.path.join(out, "catalog.json"), "rb") as f:
        body = f.read()
    catalog = json.loads(body)
    live = published(url)
    name = f"catalog/{hashlib.sha256(body).hexdigest()[:16]}.json"
    if live and live["path"] == name:
        print(f"{name} published, skipping")
        os.remove(os.path.join(out, "catalog.json"))
        return
    new = counts(catalog)
    if live and (lost := dropped(live["counts"], new)):
        sys.exit(f"not publishing, sets lost cards (was, now): {lost}")
    assert re.fullmatch(r"catalog/[0-9a-f]{16}\.json", name)
    os.makedirs(os.path.join(out, "catalog"), exist_ok=True)
    shutil.move(os.path.join(out, "catalog.json"), os.path.join(out, name))
    with open(os.path.join(out, "catalog.json"), "w") as f:
        json.dump({"path": name, "version": catalog["version"], "counts": new}, f, sort_keys=True)
    print(f"wrote {out}/{name} and its pointer")


if __name__ == "__main__":
    if sys.argv[1:2] == ["build"] and len(sys.argv) == 3:
        build(sys.argv[2])
    elif sys.argv[1:2] == ["publish"] and len(sys.argv) == 4:
        publish(*sys.argv[2:])
    else:
        sys.exit(__doc__)
