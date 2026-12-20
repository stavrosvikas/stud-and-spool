"""Fetch a LEGO set's full part list (part, colour, quantity) from the Rebrickable API v3.

Usage: python inventory.py <set_number> <out_dir>
  set_number: 40692 or 40692-1 (the -1 is added if missing)
API key: env var REBRICKABLE_API_KEY, or the first line of %USERPROFILE%\\.rebrickable_key
Writes: <out_dir>/inventory.json and <out_dir>/inventory.csv
"""
import csv, json, os, sys, time, urllib.request, urllib.error
from pathlib import Path

API = "https://rebrickable.com/api/v3/lego"
UA = "lego-set-to-stl/1.0"
STICKER_CAT = 58  # Rebrickable part category "Stickers"


def api_key():
    k = os.environ.get("REBRICKABLE_API_KEY", "").strip()
    if not k:
        f = Path.home() / ".rebrickable_key"
        if f.exists():
            k = f.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    if not k:
        raise RuntimeError("No Rebrickable API key: set REBRICKABLE_API_KEY or create %USERPROFILE%\\.rebrickable_key")
    return k


def get(url, key):
    for attempt in range(5):
        req = urllib.request.Request(url, headers={"Authorization": f"key {key}", "User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:  # rate limit: ~1 request/second
                time.sleep(2 + attempt * 2)
                continue
            if e.code == 404:
                raise RuntimeError(f"Set not found on Rebrickable: {url}")
            if e.code in (401, 403):
                raise RuntimeError("Rebrickable refused the API key (401/403). Check the key.")
            raise
    raise RuntimeError("Rebrickable kept rate-limiting; try again in a minute.")


def paged(url, key):
    out = []
    while url:
        d = get(url, key)
        out += d["results"]
        url = d.get("next")
        if url:
            time.sleep(1.1)
    return out


def fetch_inventory(set_num, out):
    set_num = set_num.strip()
    if "-" not in set_num:
        set_num += "-1"
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    key = api_key()

    info = get(f"{API}/sets/{set_num}/", key)
    time.sleep(1.1)
    rows = paged(f"{API}/sets/{set_num}/parts/?page_size=1000&inc_minifig_parts=1&inc_color_details=0", key)

    parts = []
    for r in rows:
        p, c = r["part"], r["color"]
        ext = p.get("external_ids") or {}
        parts.append({
            "part_num": p["part_num"],
            "name": p["name"],
            "ldraw": (ext.get("LDraw") or [None])[0],
            "bricklink": (ext.get("BrickLink") or [None])[0],
            "brickowl": (ext.get("BrickOwl") or [None])[0],
            "color": c["name"],
            "color_rgb": "#" + c.get("rgb", "000000"),
            "quantity": r["quantity"],
            "is_spare": r["is_spare"],
            "is_sticker": p.get("part_cat_id") == STICKER_CAT,
            "element_id": r.get("element_id"),
            "image": p.get("part_img_url"),
        })

    meta = {"set_num": info["set_num"], "name": info["name"], "year": info["year"],
            "num_parts": info["num_parts"], "image": info.get("set_img_url")}
    (out / "inventory.json").write_text(json.dumps({"set": meta, "parts": parts}, indent=2, ensure_ascii=False), encoding="utf-8")
    with open(out / "inventory.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(parts[0].keys()) if parts else ["part_num"])
        w.writeheader(); w.writerows(parts)

    return {"set": meta, "parts": parts}


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    d = fetch_inventory(sys.argv[1], sys.argv[2])
    meta, parts = d["set"], d["parts"]
    real = [p for p in parts if not p["is_spare"]]
    print(f"{meta['set_num']} {meta['name']} ({meta['year']}): {sum(p['quantity'] for p in real)} pieces, "
          f"{len({p['part_num'] for p in real})} unique parts, {len({p['color'] for p in real})} colours, "
          f"{sum(p['quantity'] for p in parts if p['is_spare'])} spares")


if __name__ == "__main__":
    main()
