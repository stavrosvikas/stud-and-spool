"""Convert LDraw parts to binary STL (pure Python, no dependencies).

Usage: python ldraw2stl.py <ldraw_dir> <inventory.json> <out_dir> [--scale 1.0] [--include-spares]
  ldraw_dir: unzipped LDraw library (the folder that holds parts/ and p/)
Writes one STL per (colour, part) under <out_dir>/<Colour>/<part>__x<qty>.stl,
plus <out_dir>/missing.csv listing parts LDraw does not have (export those from Mecabricks).

Units: 1 LDU = 0.4 mm, so a 1x1 brick is 8 x 8 x 9.6 mm at scale 1.0. Z is up.
Winding follows LDraw BFC, so certified parts come out with outward normals.
"""
import csv, json, re, struct, sys
from pathlib import Path

LDU_MM = 0.4


class Library:
    def __init__(self, root):
        self.root = Path(root)
        self.dirs = [self.root / "parts", self.root / "p", self.root / "models",
                     self.root / "unofficial" / "parts", self.root / "unofficial" / "p"]
        self.cache = {}
        self.index = {}
        for d in self.dirs:
            if d.is_dir():
                for f in d.rglob("*.dat"):
                    rel = str(f.relative_to(d)).lower().replace("/", "\\")
                    self.index.setdefault(rel, f)

    def find(self, name):
        return self.index.get(name.lower().replace("/", "\\"))

    def triangles(self, name, depth=0):
        """Triangles of a file in its own coordinates, wound CCW (outward)."""
        key = name.lower()
        if key in self.cache:
            return self.cache[key]
        path = self.find(name)
        if path is None or depth > 40:
            self.cache[key] = None
            return None
        tris = []
        ccw = True
        invert_next = False
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            t = raw.split()
            if not t:
                continue
            kind = t[0]
            if kind == "0":
                up = [x.upper() for x in t[1:]]
                if up[:1] == ["BFC"]:
                    if "INVERTNEXT" in up:
                        invert_next = True
                    if "CW" in up:
                        ccw = False
                    if "CCW" in up:
                        ccw = True
                continue
            if kind == "1" and len(t) >= 15:
                v = list(map(float, t[2:14]))
                x, y, z, a, b, c, d, e, f, g, h, i = v
                sub = self.triangles(" ".join(t[14:]), depth + 1)
                invert = invert_next
                invert_next = False
                if not sub:
                    continue
                det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
                flip = invert ^ (det < 0)
                for tri in sub:
                    pts = [(a * p[0] + b * p[1] + c * p[2] + x,
                            d * p[0] + e * p[1] + f * p[2] + y,
                            g * p[0] + h * p[1] + i * p[2] + z) for p in tri]
                    tris.append((pts[0], pts[2], pts[1]) if flip else tuple(pts))
                continue
            invert_next = False
            if kind == "3" and len(t) >= 11:
                p = [tuple(map(float, t[2 + 3 * k:5 + 3 * k])) for k in range(3)]
                tris.append((p[0], p[1], p[2]) if ccw else (p[0], p[2], p[1]))
            elif kind == "4" and len(t) >= 14:
                p = [tuple(map(float, t[2 + 3 * k:5 + 3 * k])) for k in range(4)]
                for q in ((p[0], p[1], p[2]), (p[0], p[2], p[3])):
                    tris.append(q if ccw else (q[0], q[2], q[1]))
        self.cache[key] = tris
        return tris


def write_stl(path, tris, scale):
    s = LDU_MM * scale
    path.parent.mkdir(parents=True, exist_ok=True)
    out = []
    zmin = min(-p[1] for tri in tris for p in tri)  # LDraw -Y is up; put the part on the bed (z=0)
    for tri in tris:
        q = [(p[0] * s, p[2] * s, (-p[1] - zmin) * s) for p in tri]  # (x, y, z) -> (x, z, -y), right-handed
        ux, uy, uz = (q[1][k] - q[0][k] for k in range(3))
        vx, vy, vz = (q[2][k] - q[0][k] for k in range(3))
        n = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
        ln = (n[0] ** 2 + n[1] ** 2 + n[2] ** 2) ** 0.5
        if ln == 0:
            continue
        out.append(struct.pack("<12fH", n[0] / ln, n[1] / ln, n[2] / ln, *q[0], *q[1], *q[2], 0))
    with open(path, "wb") as f:
        f.write(b"ldraw2stl".ljust(80, b" "))
        f.write(struct.pack("<I", len(out)))
        f.writelines(out)
    return len(out)


def safe(s):
    return re.sub(r'[<>:"/\\|?*]+', "-", s).strip()


def candidates(p):
    names = [p.get("ldraw"), p["part_num"]]
    base = re.sub(r"(pr|pat|px)\d+[a-z]*$", "", p["part_num"])  # printed -> plain mould
    names.append(base)
    names.append(re.sub(r"[a-z]$", "", base))
    seen = []
    for n in names:
        if n and n not in seen:
            seen.append(n)
    return seen


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 3:
        sys.exit(__doc__)
    scale = 1.0
    if "--scale" in sys.argv:
        scale = float(sys.argv[sys.argv.index("--scale") + 1])
        args = [a for a in args if a != str(sys.argv[sys.argv.index("--scale") + 1])]
    spares = "--include-spares" in sys.argv
    lib = Library(args[0])
    if not lib.index:
        sys.exit(f"No LDraw parts found under {args[0]}")
    inv = json.loads(Path(args[1]).read_text(encoding="utf-8"))
    out = Path(args[2])

    merged = {}
    for p in inv["parts"]:
        if p["is_sticker"] or (p["is_spare"] and not spares):
            continue
        k = (p["color"], p["part_num"])
        if k in merged:
            merged[k]["quantity"] += p["quantity"]
        else:
            merged[k] = dict(p)

    done, missing = 0, []
    for (color, part_num), p in sorted(merged.items()):
        tris, used = None, None
        for name in candidates(p):
            tris = lib.triangles(name + ".dat")
            if tris:
                used = name
                break
        if not tris:
            missing.append(p)
            continue
        n = write_stl(out / safe(color) / f"{safe(part_num)}__x{p['quantity']}.stl", tris, scale)
        note = "" if used == part_num else f" (from LDraw {used})"
        print(f"ok  {color:24} {part_num:14} x{p['quantity']:<3} {n} tris{note}")
        done += 1

    with open(out / "missing.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["part_num", "name", "color", "quantity", "bricklink", "brickowl"])
        for p in missing:
            w.writerow([p["part_num"], p["name"], p["color"], p["quantity"], p["bricklink"], p["brickowl"]])
    print(f"\n{done} STL files written, {len(missing)} parts not in LDraw (see missing.csv)")


if __name__ == "__main__":
    main()
