"""Precompute volume and size (mm, scale 1) of every LDraw part → data/part_metrics.json.

The web version uses this table to estimate filament, plates and print time without the LDraw library.
Usage: python build_metrics.py <ldraw_dir> <out_json>
"""
import json, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from ldraw2stl import Library, LDU_MM  # noqa: E402


def measure(tris):
    vol = 0.0
    lo = [1e9] * 3; hi = [-1e9] * 3
    for a, b, c in tris:
        vol += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
        for p in (a, b, c):
            for k in range(3):
                if p[k] < lo[k]: lo[k] = p[k]
                if p[k] > hi[k]: hi[k] = p[k]
    s = LDU_MM
    # LDraw (x, y, z) → print (x, z, -y): width x, depth z, height y
    return [round(abs(vol) * s ** 3, 1), round((hi[0] - lo[0]) * s, 2), round((hi[2] - lo[2]) * s, 2), round((hi[1] - lo[1]) * s, 2)]


def main():
    lib = Library(sys.argv[1])
    parts = sorted((Path(sys.argv[1]) / "parts").glob("*.dat"))
    out, t0 = {}, time.time()
    for i, f in enumerate(parts):
        try:
            tris = lib.triangles(f.name)
            if tris:
                out[f.stem.lower()] = measure(tris)
        except Exception as e:
            print("skip", f.name, e)
        if i % 2000 == 0:
            print(f"{i}/{len(parts)}  {time.time() - t0:.0f}s", flush=True)
            if len(lib.cache) > 30000:  # keep memory in check; primitives get re-read
                lib.cache.clear()
    Path(sys.argv[2]).write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"done: {len(out)} parts in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
