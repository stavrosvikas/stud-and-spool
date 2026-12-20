"""Download the official LEGO building-instruction PDFs for a set from lego.com.

Usage: python instructions.py <set_number> <out_dir>
  set_number: 40692 (no -1 suffix; it is stripped if given)
Writes every booklet PDF the lego.com page links to into <out_dir>/instructions/.
"""
import re, sys, urllib.request
from pathlib import Path

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    set_num = sys.argv[1].split("-")[0]
    out = Path(sys.argv[2]) / "instructions"
    html = fetch(f"https://www.lego.com/en-gb/service/building-instructions/{set_num}").decode("utf-8", "replace")
    links = []
    for u in re.findall(r'https://[^"\'\s]+?\.pdf', html.replace("\\u002F", "/")):
        if u not in links:
            links.append(u)
    if not links:
        print("No PDF links on the lego.com page (older/rare set?). Open it in the browser: "
              f"https://www.lego.com/en-gb/service/building-instructions/{set_num}")
        return 1
    out.mkdir(parents=True, exist_ok=True)
    for n, u in enumerate(links, 1):
        name = f"{set_num}_booklet{n:02d}_{Path(u).name}"
        data = fetch(u)
        (out / name).write_bytes(data)
        print(f"ok  {name}  {len(data) / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
