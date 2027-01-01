#!/usr/bin/env python3
"""The daily Riftbound price log, published as static JSON to a public Cloudflare R2 bucket for the RiftTally app.

  price-log.py publish <dir> <url>
      Writes TCGCSV's latest category 89 prices to <dir>/days/<day>.json, as
      {"<productId>": {"<subTypeName>": {"market", "low", "mid"}}} with null prices left out, and the sorted list of days
      to <dir>/days.json, merged with the index published at <url>. Writes nothing when <url> has the day. The day is the
      UTC day TCGCSV last refreshed (last-updated.txt, ~20:00 UTC daily), not the clock. Chinese and Korean products
      TCGplayer doesn't list (REGIONAL) are logged from Cardmarket, in dollars, under their negated Cardmarket id.
"""
import json, os, re, sys, time, urllib.error, urllib.request

USER_AGENT = "riftbound-price-log/1.0 (+https://github.com/michael-huang87/riftbound-price-log)"
# Cardmarket ids of the region-exclusive cards and Simplified Chinese sealed products: the negated ids in the app's
# RiftCore/Sources/RiftCore/regional.json.
REGIONAL = [
    862272, 862274, 862351, 862354, 864142, 864143, 866422, 866423, 866424, 871236, 871239, 871240, 871241, 873230,
    884445, 884446, 884447, 884448, 891137, 891138, 900480, 900504, 901066, 901070, 901072, 901075, 907588, 914327,
    916878, 916943, 917119, 917120, 917123, 917140, 917141, 917151, 917605, 917606, 924950, 926395, 926401,
]


def get(url):
    time.sleep(0.25)  # TCGCSV usage guidelines
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=60) as r:
        return r.read()


def today():
    """TCGCSV's groups and the UTC day it last refreshed the prices. Not the groups file's Last-Modified: that moves
    only when a set is added, and the prices refresh daily under it."""
    day = get("https://tcgcsv.com/last-updated.txt").decode()[:10]  # "2026-10-25T20:05:50+0000"
    # The day names a file and a bucket key: never let a malformed response write outside days/.
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        sys.exit(f"unexpected last-updated.txt: {day!r}")
    return json.loads(get("https://tcgcsv.com/tcgplayer/89/groups"))["results"], day


def fetch(groups):
    """Every group's prices, as the JSON the app reads for a day."""
    prices = {}
    for group in groups:
        for row in json.loads(get(f"https://tcgcsv.com/tcgplayer/89/{group['groupId']}/prices"))["results"]:
            quote = {k: row[f"{k}Price"] for k in ("market", "low", "mid") if row[f"{k}Price"] is not None}
            if quote:
                prices.setdefault(str(row["productId"]), {})[row["subTypeName"]] = quote
    if not prices:
        sys.exit("no prices returned, not logging an empty day")
    print(f"fetched {sum(map(len, prices.values()))} prices for {len(prices)} products")
    return prices


def convert(guides, rate):
    """Cardmarket's euro trend for each REGIONAL product, in dollars, as `fetch` has prices. It writes a finish with no
    sales as 0 or null."""
    prices = {}
    for guide in guides:
        if guide["idProduct"] in REGIONAL:
            quotes = {finish: {"market": round(guide[key] * rate, 2)}
                      for finish, key in (("Normal", "trend"), ("Foil", "trend-foil")) if guide.get(key)}
            if quotes:
                prices[str(-guide["idProduct"])] = quotes
    return prices


def regional(url, days):
    """Today's REGIONAL prices, or the last published day's when Cardmarket or the rate is down: a day is logged once, so
    one without them would dent every chart holding one of these for good."""
    try:
        guides = json.loads(get("https://downloads.s3.cardmarket.com/productCatalog/priceGuide/price_guide_22.json"))
        rate = json.loads(get("https://api.frankfurter.dev/v1/latest?base=EUR&symbols=USD"))
        prices = convert(guides["priceGuides"], rate["rates"]["USD"])
        if not prices:
            raise ValueError("no regional prices")
    except (OSError, ValueError, KeyError) as e:
        print(f"regional prices not fetched, keeping the last day's: {e!r}")
        last = json.loads(get(f"{url.rstrip('/')}/days/{max(days)}.json")) if days else {}
        prices = {k: v for k, v in last.items() if k.startswith("-")}
    print(f"{len(prices)} regional products")
    return prices


def published(url):
    """The days already in the bucket. The query string skips a cached copy, so a stale index never drops a day."""
    # A trailing slash would ask for "//days.json", miss, and read as an empty bucket: the new index would drop every day.
    try:
        return json.loads(get(f"{url.rstrip('/')}/days.json?{int(time.time())}"))
    except urllib.error.HTTPError as e:
        if e.code == 404:  # an empty bucket
            return []
        raise


def write(out, days, day, prices):
    """One day's file, then the index naming it."""
    os.makedirs(os.path.join(out, "days"), exist_ok=True)
    with open(os.path.join(out, "days", f"{day}.json"), "w") as f:
        f.write(prices)
    days.append(day)
    with open(os.path.join(out, "days.json"), "w") as f:
        json.dump(sorted(set(days)), f)
    print(f"wrote {out}/days/{day}.json")


def publish(out, url):
    groups, day = today()
    days = published(url)
    if day in days:
        print(f"{day} published, skipping")
        return
    write(out, days, day, json.dumps(fetch(groups) | regional(url, days), sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    if sys.argv[1:2] == ["publish"] and len(sys.argv) == 4:
        publish(*sys.argv[2:])
    else:
        sys.exit(__doc__)
