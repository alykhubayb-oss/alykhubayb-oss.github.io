#!/usr/bin/env python3
"""Builds deal-finder/daraz_deals.json from the Daraz affiliate Open API.

It needs three values from the Daraz affiliate portal (Integration > Open API), given as
environment variables, never written in a file:
  DARAZ_APP_KEY, DARAZ_APP_SECRET, DARAZ_USER_TOKEN
Optional: DARAZ_CATEGORIES, comma-separated Level-1 category ids to keep (all when empty).

When any of the three is missing it says so and changes nothing, so the scheduled job stays
green until the keys are added. Standard library only.
"""
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.parse
import urllib.request

API = "https://api.daraz.pk/rest"
OUT = os.path.join(os.path.dirname(__file__), "..", "deal-finder", "daraz_deals.json")
KEEP = 30
PAGES = 4
PAGE_SIZE = 50


def sign(secret, path, params):
    """Daraz / Lazada Open Platform signature: HMAC-SHA256 over the API path followed by every
    parameter as key+value in key order, upper-case hex."""
    text = path + "".join(k + str(params[k]) for k in sorted(params))
    return hmac.new(secret.encode(), text.encode(), hashlib.sha256).hexdigest().upper()


def call(key, secret, path, params):
    p = {k: str(v) for k, v in params.items() if v is not None and v != ""}
    p.update({"app_key": key, "timestamp": str(int(time.time() * 1000)), "sign_method": "sha256"})
    p["sign"] = sign(secret, path, p)
    url = API + path + "?" + urllib.parse.urlencode(p)
    req = urllib.request.Request(url, headers={"User-Agent": "DealFinderPK-feed/1.0"})
    with urllib.request.urlopen(req, timeout=40) as r:
        body = json.loads(r.read().decode("utf-8"))
    code = str(body.get("code", "0"))
    if code not in ("0", "", "None"):
        raise RuntimeError("%s answered %s: %s" % (path, code, body.get("message") or body.get("msg")))
    return body


def find_list(o, field):
    """The first list of objects anywhere in the answer whose items have this field."""
    if isinstance(o, list):
        if o and isinstance(o[0], dict) and field in o[0]:
            return o
        for x in o:
            got = find_list(x, field)
            if got:
                return got
    elif isinstance(o, dict):
        for x in o.values():
            got = find_list(x, field)
            if got:
                return got
    return []


def num(v):
    try:
        return int(round(float(str(v).replace(",", ""))))
    except (TypeError, ValueError):
        return 0


def first_picture(p):
    if isinstance(p, list):
        p = p[0] if p else ""
    p = str(p or "").strip()
    if p.startswith("//"):
        p = "https:" + p
    return p if p.startswith("https://") else ""


def build(key, secret, token, categories):
    products = {}
    for cat in categories or [None]:
        for page in range(1, PAGES + 1):
            body = call(key, secret, "/marketing/product/feed",
                        {"offerType": 1, "userToken": token, "categoryL1": cat, "page": page, "limit": PAGE_SIZE})
            rows = find_list(body, "productId")
            for r in rows:
                pid = str(r.get("productId", "")).strip()
                if not pid or r.get("outOfStock") in (True, "true", 1):
                    continue
                products[pid] = r
            if len(rows) < PAGE_SIZE:
                break
            time.sleep(1)
    best = sorted(products.values(), key=lambda r: num(r.get("sales7d")), reverse=True)[: KEEP * 2]

    links = {}
    ids = [str(r["productId"]) for r in best]
    for i in range(0, len(ids), 100):
        body = call(key, secret, "/marketing/getlink",
                    {"userToken": token, "inputType": "productId", "inputValue": ",".join(ids[i:i + 100]),
                     "subId1": "dealfinder-app"})
        for r in find_list(body, "regularPromotionLink"):
            link = str(r.get("regularPromotionLink") or "")
            if link.startswith("https://"):
                links[str(r.get("productId"))] = link
        time.sleep(1)

    items = []
    for r in best:
        pid = str(r["productId"])
        price = num(r.get("discountPrice"))
        title = str(r.get("productName") or "").strip()
        if pid not in links or price <= 0 or not title:
            continue
        items.append({
            "productId": pid,
            "title": title,
            "price": price,
            "image": first_picture(r.get("pictures")),
            "url": links[pid],
            "brand": str(r.get("brandName") or ""),
            "sales7d": num(r.get("sales7d")),
            "outOfStock": False,
        })
        if len(items) >= KEEP:
            break
    return items


def main():
    key, secret, token = (os.environ.get(n, "").strip() for n in ("DARAZ_APP_KEY", "DARAZ_APP_SECRET", "DARAZ_USER_TOKEN"))
    if not (key and secret and token):
        print("Daraz keys aren't added yet, so the Daraz list stays as it is.")
        return 0
    cats = [c.strip() for c in os.environ.get("DARAZ_CATEGORIES", "").split(",") if c.strip()]
    items = build(key, secret, token, cats)
    if not items:
        print("Daraz returned no products with links; keeping the old list.")
        return 0
    data = {"asOf": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "note": "From Daraz's affiliate program. Prices can change on Daraz.",
            "items": items}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("Saved %d Daraz products." % len(items))
    return 0


if __name__ == "__main__":
    sys.exit(main())
