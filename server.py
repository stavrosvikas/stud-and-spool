"""Stud & Spool — local server (Python stdlib only).

Double-click "Start Stud & Spool.bat", or:  python server.py [port]   (default 8830)
Serves the app at http://localhost:8830 and does the things a web page cannot:
part lists with the saved Rebrickable key, the LDraw library, STL/3MF files,
instruction PDFs, and "download everything" into an organised folder.
"""
import json, math, os, re, shutil, struct, sys, threading, traceback, urllib.parse, urllib.request, webbrowser, zipfile
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "lib"))
import inventory as inv_mod                      # noqa: E402
from ldraw2stl import Library, candidates, safe, LDU_MM  # noqa: E402

CONFIG = ROOT / "config.json"
DEFAULT_BASE = Path.home() / "Documents" / "Stud & Spool"
LDRAW_ZIP_URL = "https://library.ldraw.org/library/updates/complete.zip"
UA_WEB = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"


def cfg():
    c = {"base": str(DEFAULT_BASE)}
    if CONFIG.exists():
        c.update(json.loads(CONFIG.read_text(encoding="utf-8")))
    return c


def save_cfg(c):
    CONFIG.write_text(json.dumps(c, indent=2, ensure_ascii=False), encoding="utf-8")


def base():
    b = Path(cfg()["base"]); b.mkdir(parents=True, exist_ok=True); return b


def ldraw_dir():
    c = cfg()
    return Path(c["ldraw"]) if c.get("ldraw") else base() / "_ldraw" / "ldraw"


_lib, _lib_lock, _mesh = None, threading.Lock(), {}
jobs = {"ldraw": {"state": "idle", "progress": 0, "msg": ""}, "export": {"state": "idle", "progress": 0, "msg": ""}}


def lib():
    global _lib
    with _lib_lock:
        if _lib is None and (ldraw_dir() / "parts").is_dir():
            _lib = Library(ldraw_dir())
        return _lib


def norm_set(n):
    n = n.strip()
    return n if "-" in n else n + "-1"


# ---------- geometry ----------
def part_mesh(part_num, ldraw, scale):
    key = (part_num, ldraw, scale)
    if key in _mesh:
        return _mesh[key]
    L, res = lib(), None
    if L:
        for name in candidates({"part_num": part_num, "ldraw": ldraw}):
            t = L.triangles(name + ".dat")
            if t:
                s = LDU_MM * scale
                tris = [tuple((p[0] * s, p[2] * s, -p[1] * s) for p in tri) for tri in t]
                mn = [min(p[k] for tri in tris for p in tri) for k in range(3)]
                res = [tuple((p[0] - mn[0], p[1] - mn[1], p[2] - mn[2]) for p in tri) for tri in tris]
                break
    _mesh[key] = res
    return res


def write_stl(path, tris):
    path.parent.mkdir(parents=True, exist_ok=True)
    rec = []
    for q in tris:
        u = [q[1][k] - q[0][k] for k in range(3)]; v = [q[2][k] - q[0][k] for k in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        ln = math.sqrt(sum(c * c for c in n))
        if ln == 0:
            continue
        rec.append(struct.pack("<12fH", n[0] / ln, n[1] / ln, n[2] / ln, *q[0], *q[1], *q[2], 0))
    with open(path, "wb") as f:
        f.write(b"Stud & Spool".ljust(80, b" ")); f.write(struct.pack("<I", len(rec))); f.writelines(rec)


def write_3mf(path, items):
    """items: [(name, tris, x, y)] — each part its own object, placed on a 256x256 plate."""
    objs, build = [], []
    for i, (name, tris, tx, ty) in enumerate(items, 1):
        idx, verts, faces = {}, [], []
        for tri in tris:
            ids = []
            for p in tri:
                k = (round(p[0], 4), round(p[1], 4), round(p[2], 4))
                if k not in idx:
                    idx[k] = len(verts); verts.append(k)
                ids.append(idx[k])
            if len(set(ids)) == 3:
                faces.append(ids)
        objs.append(f'<object id="{i}" name="{name}" type="model"><mesh><vertices>'
                    + "".join(f'<vertex x="{a}" y="{b}" z="{c}"/>' for a, b, c in verts)
                    + "</vertices><triangles>"
                    + "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in faces)
                    + "</triangles></mesh></object>")
        build.append(f'<item objectid="{i}" transform="1 0 0 0 1 0 0 0 1 {tx:.3f} {ty:.3f} 0"/>')
    model = ('<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
             + "".join(objs) + "</resources><build>" + "".join(build) + "</build></model>")
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", model)


# ---------- data ----------
def get_set(num):
    num = norm_set(num)
    cache = base() / "_cache"
    f = cache / num / "inventory.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    return inv_mod.fetch_inventory(num, cache / num)


def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA_WEB}), timeout=90) as r:
        return r.read()


def instruction_links(num):
    html = fetch(f"https://www.lego.com/en-gb/service/building-instructions/{num.split('-')[0]}").decode("utf-8", "replace")
    out = []
    for u in re.findall(r'https://[^"\'\s]+?\.pdf', html.replace("\\u002F", "/")):
        if u not in out:
            out.append(u)
    return out


def export(body):
    """Write everything for one set into <base>/<set> <name>/, organised in numbered folders."""
    j = jobs["export"]
    try:
        num = norm_set(body["num"]); scale = float(body.get("scale", 1)); data = get_set(num)
        meta = data["set"]
        dest = base() / safe(f"{meta['set_num']} {meta['name']}" + (f" x{scale:g}" if scale != 1 else ""))
        dest.mkdir(parents=True, exist_ok=True)
        plates = body.get("plates", [])
        total = max(1, len(plates) + 2)
        j.update(state="running", progress=0, msg="Λίστα κομματιών…", folder=str(dest))

        # 1. part list + colour summary
        d1 = dest / "1 Λίστα κομματιών"; d1.mkdir(exist_ok=True)
        rows = body.get("parts", [])
        with open(d1 / "κομμάτια.csv", "w", encoding="utf-8-sig", newline="") as f:
            f.write("Χρώμα;Κωδικός;Όνομα;Ποσότητα;Όγκος mm3;Διαστάσεις mm\n")
            for p in rows:
                f.write(f"{p['color']};{p['part_num']};{p['name'].replace(';', ',')};{p['qty']};{p.get('vol', '')};{p.get('size', '')}\n")
        with open(d1 / "χρώματα.csv", "w", encoding="utf-8-sig", newline="") as f:
            f.write("Χρώμα;Hex;Κομμάτια;Plates;Ώρες (εκτίμηση);Νήμα g;Πρόταση νήματος\n")
            for c in body.get("colors", []):
                f.write(f"{c['color']};{c['rgb']};{c['pieces']};{c['plates']};{c['hours']};{c['grams']};{c['mix']}\n")
        if body.get("stickers"):
            (d1 / "αυτοκόλλητα.txt").write_text("\n".join(body["stickers"]), encoding="utf-8")

        # 2. instructions
        j.update(progress=round(100 / total), msg="Οδηγίες από lego.com…")
        d2 = dest / "2 Οδηγίες"; d2.mkdir(exist_ok=True)
        try:
            for n, u in enumerate(instruction_links(num), 1):
                p = d2 / f"Βιβλίο {n:02d} - {Path(u).name}"
                if not p.exists():
                    p.write_bytes(fetch(u))
        except Exception as e:
            (d2 / "ΔΕΝ ΒΡΕΘΗΚΑΝ.txt").write_text(f"lego.com: {e}\nhttps://www.lego.com/service/building-instructions/{num.split('-')[0]}", encoding="utf-8")

        # 3. plates (3MF) and 4. single STLs, one folder per colour
        missing = []
        for i, pl in enumerate(plates, 1):
            j.update(progress=round((i + 1) / total * 100), msg=f"Plate {i}/{len(plates)} · {pl['color']}")
            items = []
            for it in pl["items"]:
                tris = part_mesh(it["part_num"], it.get("ldraw"), scale)
                if not tris:
                    continue
                items.append((it["part_num"], tris, it["x"], it["y"]))
                stl = dest / "4 STL ανά κομμάτι" / safe(pl["color"]) / f"{safe(it['part_num'])} x{it.get('qty_total', '')}.stl".replace(" x.stl", ".stl")
                if not stl.exists():
                    write_stl(stl, tris)
            write_3mf(dest / "3 Plates για εκτύπωση" / safe(pl["color"]) / f"{safe(pl['color'])} - plate {pl['index']:02d}.3mf", items)
        for p in rows:
            if p.get("missing"):
                missing.append(f"{p['part_num']}\t{p['color']}\tx{p['qty']}\t{p['name']}")
        if missing:
            (dest / "4 STL ανά κομμάτι").mkdir(parents=True, exist_ok=True)
            (dest / "4 STL ανά κομμάτι" / "ΛΕΙΠΟΥΝ - βγάλ' τα από Mecabricks.txt").write_text(
                "Αυτά δεν υπάρχουν στη βιβλιοθήκη LDraw. Βρες τα στο mecabricks.com → Workshop → File → Export → STL.\n\n" + "\n".join(missing), encoding="utf-8")

        (dest / "ΔΙΑΒΑΣΕ ΜΕ.txt").write_text(
            f"{meta['set_num']} {meta['name']} ({meta['year']}) — κλίμακα {scale:g}×\n\n"
            "1 Λίστα κομματιών  → όλα τα κομμάτια, τα χρώματα και ποιο νήμα/μίξη να βάλεις\n"
            "2 Οδηγίες          → τα επίσημα PDF χτισίματος\n"
            "3 Plates           → άνοιξε κάθε .3mf στο Bambu Studio, ένα χρώμα ανά plate, Slice, Print\n"
            "4 STL ανά κομμάτι  → μεμονωμένα κομμάτια, για ανατύπωση\n\n"
            "Ρυθμίσεις: μικρότερο layer height, supports μόνο σε critical regions. Τύπωσε πρώτα ένα 2x4 τουβλάκι και έλεγξε πώς κουμπώνει.\n"
            "Οι χρόνοι είναι εκτίμηση· ο πραγματικός χρόνος βγαίνει στο Slice.\n", encoding="utf-8")
        j.update(state="done", progress=100, msg="Έτοιμο", folder=str(dest))
    except Exception as e:
        traceback.print_exc()
        j.update(state="error", msg=str(e))


def download_ldraw():
    j = jobs["ldraw"]
    try:
        dest = ldraw_dir().parent; dest.mkdir(parents=True, exist_ok=True)
        zpath = dest / "complete.zip"
        j.update(state="running", progress=0, msg="Κατέβασμα LDraw…")
        with urllib.request.urlopen(urllib.request.Request(LDRAW_ZIP_URL, headers={"User-Agent": "stud-and-spool"}), timeout=60) as r, open(zpath, "wb") as f:
            total, got = int(r.headers.get("Content-Length") or 0), 0
            while (b := r.read(1 << 20)):
                f.write(b); got += len(b); j["progress"] = round(got / total * 100) if total else 0
        j.update(msg="Αποσυμπίεση…")
        with zipfile.ZipFile(zpath) as z:
            z.extractall(dest)
        zpath.unlink()
        global _lib
        _lib = None; _mesh.clear(); lib()
        j.update(state="done", progress=100, msg="Έτοιμο")
    except Exception as e:
        j.update(state="error", msg=str(e))


def pick_folder(start):
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk(); root.withdraw(); root.attributes("-topmost", True)
    p = filedialog.askdirectory(initialdir=start, title="Πού να μπαίνουν τα σετ;")
    root.destroy()
    return p


# ---------- http ----------
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
        ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query))
        try:
            if u.path == "/api/status":
                try:
                    inv_mod.api_key(); key = True
                except Exception:
                    key = False
                return self.send(200, {"local": True, "key": key, "ldraw": (ldraw_dir() / "parts").is_dir(),
                                       "base": str(base()), "jobs": jobs})
            if u.path == "/api/set":
                return self.send(200, get_set(q["num"]))
            if u.path == "/api/instructions":
                return self.send(200, {"links": instruction_links(norm_set(q["num"]))})
            if u.path == "/api/open":
                p = Path(q.get("path") or base())
                if p.exists():
                    os.startfile(str(p))
                return self.send(200, {"ok": True})
            if u.path == "/api/pick":
                p = pick_folder(str(base()))
                if p:
                    c = cfg(); c["base"] = p; save_cfg(c)
                return self.send(200, {"base": str(base())})
            # static files of the app
            rel = urllib.parse.unquote(u.path.lstrip("/")) or "index.html"
            p = (ROOT / rel).resolve()
            if ROOT in p.parents and p.is_file() and not p.name.startswith(".") and p.name != "config.json":
                return self.send(200, p.read_bytes(), MIME.get(p.suffix.lower(), "application/octet-stream"))
            return self.send(404, {"error": "not found"})
        except Exception as e:
            traceback.print_exc()
            return self.send(500, {"error": str(e)})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        try:
            if u.path == "/api/ldraw/download":
                if jobs["ldraw"]["state"] != "running":
                    threading.Thread(target=download_ldraw, daemon=True).start()
                return self.send(200, jobs["ldraw"])
            if u.path == "/api/export":
                if jobs["export"]["state"] != "running":
                    jobs["export"].update(state="running", progress=0, msg="Ξεκινάω…")
                    threading.Thread(target=export, args=(body,), daemon=True).start()
                return self.send(200, jobs["export"])
            return self.send(404, {"error": "not found"})
        except Exception as e:
            traceback.print_exc()
            return self.send(500, {"error": str(e)})


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8830
    url = f"http://localhost:{port}"
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    except OSError:
        print(f"Already running → {url}"); webbrowser.open(url); sys.exit(0)
    print(f"Stud & Spool → {url}   (κλείσε αυτό το παράθυρο για να σταματήσει)")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    srv.serve_forever()
