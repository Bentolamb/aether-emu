#!/usr/bin/env python3
"""Pull Google's software KeyMint out of a Cuttlefish arm64 image zip.

  python get_keymint.py aosp_cf_arm64_only_phone-img-XXXX.zip

Writes keymint.zip next to where you run it (small: push it to the repo).
Needs no extra modules. If the image is EROFS it uses fsck.erofs, directly or through WSL
(Ubuntu: sudo apt install erofs-utils).
"""
import io, os, shutil, struct, subprocess, sys, zipfile

APEX = "com.android.hardware.keymint.rust_nonsecure"
here = os.path.dirname(os.path.abspath(__file__))

def ext4_reader():
    for p in (os.path.join(here, "patch_vendor.py"), os.path.join(here, "tools", "patch_vendor.py"), "patch_vendor.py"):
        if os.path.isfile(p):
            ns = {}; exec(open(p, encoding="utf-8").read().split("def main")[0], ns); return ns["Ext4"]
    sys.exit("put patch_vendor.py (from tools/) next to this script")

def unsparse(src, dst):
    with open(src, "rb") as f, open(dst, "wb") as o:
        hdr = f.read(28)
        magic, _, _, fh, ch, bs, _, chunks, _ = struct.unpack("<IHHHHIIII", hdr)
        if magic != 0xED26FF3A: return False
        f.seek(fh)
        for _ in range(chunks):
            typ, _, n, total = struct.unpack("<HHII", f.read(12)); f.read(ch - 12)
            if typ == 0xCAC1:
                left = n * bs
                while left:
                    b = f.read(min(left, 1 << 22)); o.write(b); left -= len(b)
            elif typ == 0xCAC2:
                v = f.read(4)
                if v == b"\0\0\0\0": o.seek(n * bs, 1)
                else:
                    for _ in range(n): o.write(v * (bs // 4))
            elif typ == 0xCAC3: o.seek(n * bs, 1)
            elif typ == 0xCAC4: f.read(total - ch)
        o.truncate()
    return True

def carve_vendor(super_img, out):
    """vendor / vendor_a out of an Android 'super' image (LP metadata)."""
    with open(super_img, "rb") as f:
        f.seek(12288); h = f.read(4096)
        if struct.unpack_from("<I", h)[0] != 0x414C5030: sys.exit("no LP metadata in super.img")
        hsize = struct.unpack_from("<I", h, 8)[0]
        (po, pn, ps), (eo, en, es) = struct.unpack_from("<III", h, 80), struct.unpack_from("<III", h, 92)
        f.seek(12288 + hsize); t = f.read(struct.unpack_from("<I", h, 44)[0])
        for i in range(pn):
            e = t[po + i * ps:po + (i + 1) * ps]
            name = e[:36].rstrip(b"\0").decode()
            _, first, num, _ = struct.unpack_from("<IIII", e, 36)
            if name in ("vendor", "vendor_a") and num:
                with open(out, "wb") as o:
                    for k in range(first, first + num):
                        sectors, typ, data, _ = struct.unpack_from("<QIQI", t, eo + k * es)
                        if typ != 0: o.seek(sectors * 512, 1); continue
                        f.seek(data * 512); left = sectors * 512
                        while left:
                            b = f.read(min(left, 1 << 22)); o.write(b); left -= len(b)
                    o.truncate()
                return
    sys.exit("no vendor partition in super.img")

def extract(img, outdir):
    """Whole filesystem (ext4 or erofs) image -> {path: bytes}."""
    with open(img, "rb") as f:
        head = f.read(2048)
    files = {}
    if head[1024:1028] == b"\xe2\xe1\xf5\xe0":
        print("  erofs image: using fsck.erofs")
        shutil.rmtree(outdir, ignore_errors=True)
        cmd = ["fsck.erofs"] if shutil.which("fsck.erofs") else ["wsl", "fsck.erofs"]
        r = subprocess.run(cmd + ["--extract=" + outdir.replace("\\", "/"), img.replace("\\", "/")])
        if r.returncode or not os.path.isdir(outdir):
            sys.exit("fsck.erofs failed. In WSL run: sudo apt install erofs-utils  then run this again.")
        for root, _, names in os.walk(outdir):
            for n in names:
                p = os.path.join(root, n)
                if os.path.isfile(p) and not os.path.islink(p):
                    with open(p, "rb") as g: files["/" + os.path.relpath(p, outdir).replace(os.sep, "/")] = g.read()
        return files
    Ext4 = ext4_reader()
    with open(img, "rb") as f:
        fs = Ext4(f, 0)
        def walk(ino, path):
            for nm, num, _ in list(fs.dir_entries(fs.inode(ino))):
                nm = nm.decode(errors="replace")
                if nm in (".", "..", "lost+found"): continue
                node = fs.inode(num); kind = node["mode"] & 0xF000
                if kind == 0x4000: walk(num, path + "/" + nm)
                elif kind == 0x8000: files[path + "/" + nm] = fs.read(node)
        walk(2, "")
    return files

def needed(elf):
    """DT_NEEDED names of a 64-bit ELF."""
    phoff, = struct.unpack_from("<Q", elf, 32); phsz, phn = struct.unpack_from("<HH", elf, 54)
    ph = [struct.unpack_from("<IIQQQQ", elf, phoff + i * phsz) for i in range(phn)]
    dyn = [(p[2], p[5]) for p in ph if p[0] == 2]
    if not dyn: return []
    tags = [struct.unpack_from("<qQ", elf, o) for o in range(dyn[0][0], dyn[0][0] + dyn[0][1], 16)]
    strtab = next(v for t, v in tags if t == 5)
    off = next(p[2] + strtab - p[3] for p in ph if p[0] == 1 and p[3] <= strtab < p[3] + p[5])
    return [elf[off + v:elf.index(b"\0", off + v)].decode() for t, v in tags if t == 1]

def main():
    if len(sys.argv) != 2: sys.exit(__doc__)
    work = "km_work"; os.makedirs(work, exist_ok=True)
    j = lambda n: os.path.join(work, n)
    with zipfile.ZipFile(sys.argv[1]) as z:
        names = z.namelist()
        src = next((n for n in ("vendor.img", "super.img") if n in names), None)
        if not src: sys.exit("no vendor.img or super.img in the zip: %s" % names)
        print("extracting", src)
        with z.open(src) as a, open(j(src), "wb") as b: shutil.copyfileobj(a, b, 1 << 22)
    raw = j("raw.img")
    img = raw if unsparse(j(src), raw) else j(src)
    if src == "super.img":
        print("carving vendor partition"); carve_vendor(img, j("vendor.img")); img = j("vendor.img")
    print("reading vendor")
    vendor = extract(img, j("vendor_fs"))
    apexes = sorted(p for p in vendor if p.startswith("/apex/") and ("keymint" in p or "gatekeeper" in p))
    print("KeyMint/gatekeeper APEXes:", apexes)
    pick = next((p for p in apexes if APEX in p), None)
    if not pick: sys.exit("%s not found" % APEX)
    with zipfile.ZipFile(io.BytesIO(vendor[pick])) as z:
        if "original_apex" in z.namelist():
            z = zipfile.ZipFile(io.BytesIO(z.read("original_apex")))
        with open(j("payload.img"), "wb") as f: f.write(z.read("apex_payload.img"))
    print("reading", APEX)
    inside = extract(j("payload.img"), j("apex_fs"))
    with zipfile.ZipFile("keymint.zip", "w", zipfile.ZIP_DEFLATED) as out:
        for p, data in inside.items():
            out.writestr(p.lstrip("/"), data)
            if data[:4] == b"\x7fELF":
                libs = needed(data); print(" ", p, len(data), "bytes, needs:", libs)
                out.writestr(p.lstrip("/") + ".needed.txt", "\n".join(libs))
    print("wrote keymint.zip", os.path.getsize("keymint.zip"), "bytes. You can delete the km_work folder.")

main()
