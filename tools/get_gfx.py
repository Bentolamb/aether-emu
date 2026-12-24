#!/usr/bin/env python3
"""Pull the software graphics stack out of a Cuttlefish arm64 image zip.

  python get_gfx.py aosp_cf_arm64_only_phone-img-XXXX.zip

Needs get_keymint.py and patch_vendor.py next to it, and fsck.erofs (WSL) for EROFS images.
Writes gfx.zip.001, .002, ... (each small enough to upload on github.com). Push them all.
"""
import io, os, re, shutil, sys, zipfile

here = os.path.dirname(os.path.abspath(__file__))
km = {"__file__": os.path.join(here, "get_keymint.py"), "__name__": "km"}
exec(open(km["__file__"], encoding="utf-8").read().split("\ndef main():")[0], km)

WANT = re.compile(r"gralloc|mapper|allocator|composer|hwc|vulkan|egl|gles|swiftshader|pastel|angle|minigbm|gbm|"
                  r"drm|graphics|cuttlefish|ranchu|goldfish", re.I)
SKIP = re.compile(r"widevine|clearkey|/drm/|mediadrm|\.(apk|odex|vdex|art)$", re.I)
PART = 20 * 1000 * 1000

def main():
    if len(sys.argv) != 2: sys.exit(__doc__)
    work = "gfx_work"; shutil.rmtree(work, ignore_errors=True); os.makedirs(work)
    j = lambda n: os.path.join(work, n)
    with zipfile.ZipFile(sys.argv[1]) as z:
        names = z.namelist()
        src = next((n for n in ("vendor.img", "super.img") if n in names), None)
        if not src: sys.exit("no vendor.img or super.img in the zip: %s" % names)
        print("extracting", src)
        with z.open(src) as a, open(j(src), "wb") as b: shutil.copyfileobj(a, b, 1 << 22)
    img = j("raw.img") if km["unsparse"](j(src), j("raw.img")) else j(src)
    if src == "super.img":
        km["carve_vendor"](img, j("vendor.img")); img = j("vendor.img")
    print("reading vendor")
    files = dict(("vendor" + p, d) for p, d in km["extract"](img, j("vendor_fs")).items())
    for n, path in enumerate(sorted(p for p in files if p.endswith((".apex", ".capex")))):
        try:
            z = zipfile.ZipFile(io.BytesIO(files[path]))
            if "original_apex" in z.namelist(): z = zipfile.ZipFile(io.BytesIO(z.read("original_apex")))
            with open(j("payload%d.img" % n), "wb") as f: f.write(z.read("apex_payload.img"))
            base = os.path.basename(path).rsplit(".", 1)[0]
            print("reading", base)
            for p, d in km["extract"](j("payload%d.img" % n), j("apex%d" % n)).items():
                files["apex/" + base + p] = d
        except (Exception, SystemExit) as e:
            print("  skipped", path, e)

    # Graphics files by name, then every library they load that the image has.
    take = {p for p in files if WANT.search(p) and not SKIP.search(p) and not p.endswith((".apex", ".capex"))}
    take |= {p for p in files if p.endswith(("build.prop", "apex_manifest.pb"))}
    libs = {}
    for p in files:
        if "/lib64/" in "/" + p: libs.setdefault(os.path.basename(p), []).append(p)
    todo, needs = list(take), {}
    while todo:
        p = todo.pop()
        if files[p][:5] != b"\x7fELF\x02": continue
        try: needs[p] = km["needed"](files[p])
        except Exception: continue
        for name in needs[p]:
            for q in libs.get(name, []):
                if q not in take: take.add(q); todo.append(q)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_LZMA) as out:
        out.writestr("LIST.txt", "".join("%10d %s\n" % (len(files[p]), p) for p in sorted(files)))
        out.writestr("NEEDED.txt", "".join("%s: %s\n" % (p, " ".join(n)) for p, n in sorted(needs.items())))
        for p in sorted(take): out.writestr(p, files[p])
    data = buf.getvalue()
    for old in os.listdir("."):
        if re.fullmatch(r"gfx\.zip\.\d{3}", old): os.remove(old)
    parts = ["gfx.zip.%03d" % (i // PART + 1) for i in range(0, len(data), PART)]
    for i, name in enumerate(parts):
        with open(name, "wb") as f: f.write(data[i * PART:(i + 1) * PART])
    print("%d files, %.1f MB -> %s. You can delete the gfx_work folder." % (len(take), len(data) / 1e6, ", ".join(parts)))

main()
