#!/usr/bin/env python3
"""Collect what the graphics swap needs to know about the Pixel side of disk.bin. Read-only.

  python list_pixel_gfx.py out/disk.bin        -> pixel_gfx.zip (small; push it)

Needs patch_vendor.py and get_keymint.py next to it (and fsck.erofs in WSL for an EROFS partition).
"""
import os, re, shutil, sys, zipfile

here = os.path.dirname(os.path.abspath(__file__))
km = {"__file__": os.path.join(here, "get_keymint.py"), "__name__": "km"}
exec(open(km["__file__"], encoding="utf-8").read().split("\ndef main():")[0], km)
pv = {"__name__": "pv"}
exec(open(os.path.join(here, "patch_vendor.py"), encoding="utf-8").read().split("\ndef main(")[0], pv)

NAME = re.compile(r"gralloc|mapper|allocator|composer|hwc|vulkan|egl|gles|angle|mali|surfaceflinger|bootanim|graphics", re.I)
KEEP = re.compile(r"/etc/vintf/|build\.prop$|/etc/init/.*(graphics|composer|hwc|gralloc|allocator|surfaceflinger|bootanim)|"
                  r"/etc/init/hw/init\.[^/]*\.rc$|/etc/(public\.libraries|linker\.config)", re.I)

def walk(fs, ino, path, out):
    for nm, num, _ in list(fs.dir_entries(fs.inode(ino))):
        nm = nm.decode(errors="replace")
        if nm in (".", "..", "lost+found"): continue
        node = fs.inode(num); kind = node["mode"] & 0xF000
        p = path + "/" + nm
        if kind == 0x4000: walk(fs, num, p, out)
        elif kind in (0x8000, 0xA000): out.append((p, node, kind == 0xA000))

def main():
    if len(sys.argv) != 2: sys.exit(__doc__)
    listing, keep = [], {}
    with open(sys.argv[1], "rb") as f, zipfile.ZipFile("pixel_gfx.zip", "w", zipfile.ZIP_DEFLATED) as out:
        for part in ("vendor_a", "system_a", "system_ext_a"):
            print("reading", part)
            try:
                found = pv["find_partition"](f, part)
                base = found[0] if isinstance(found, (tuple, list)) else found
                f.seek(base + 1024); erofs = f.read(4) == b"\xe2\xe1\xf5\xe0"
                if erofs:
                    size = found[1] if isinstance(found, (tuple, list)) else 2 << 30
                    f.seek(base)
                    with open("part.img", "wb") as o:
                        while size > 0:
                            b = f.read(min(size, 1 << 22))
                            if not b: break
                            o.write(b); size -= len(b)
                    for p, d in km["extract"]("part.img", "part_fs").items():
                        listing.append("%10d %s%s" % (len(d), part, p))
                        if KEEP.search(p) and len(d) < 300000: keep[part + p] = d
                    os.remove("part.img"); shutil.rmtree("part_fs", ignore_errors=True)
                    continue
                fs = pv["Ext4"](f, base)
                listing.append("# %s ext4, %d blocks of %d" % (part, fs.blocks, fs.bs))
                entries = []; walk(fs, 2, "", entries)
                for p, node, link in entries:
                    listing.append("%10d %s%s%s" % (node["size"], part, p, " (link)" if link else ""))
                    if not link and KEEP.search(p) and node["size"] < 300000: keep[part + p] = fs.read(node)
            except Exception as e:
                listing.append("# %s failed: %r" % (part, e)); print("  failed:", e)
        out.writestr("LIST.txt", "\n".join(listing) + "\n")
        for p, d in keep.items(): out.writestr(p, d)
    print("wrote pixel_gfx.zip", os.path.getsize("pixel_gfx.zip"), "bytes;", len(listing), "entries")

main()
