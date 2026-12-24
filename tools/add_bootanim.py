#!/usr/bin/env python3
"""Put the Pixel boot animation from product.img onto disk.bin. Run AFTER install_gfx.py, in WSL.

  python3 add_bootanim.py /mnt/c/Users/bento/out/disk.bin /mnt/c/.../product.img

The files go to /vendor/media (vendor has room once Mali is gone) and /product/media, which is an
empty folder on this disk, becomes a link to it. Needs install_gfx.py and patch_vendor.py next to it.
"""
import os, shutil, struct, sys, tempfile

here = os.path.dirname(os.path.abspath(__file__))
gx = {"__file__": os.path.join(here, "install_gfx.py"), "__name__": "gx"}
exec(open(gx["__file__"], encoding="utf-8").read().split("\ndef main():")[0], gx)
pv, dfs, run = gx["pv"], gx["dfs"], gx["run"]

def flags(img):
    with open(img, "rb") as f:
        f.seek(1024 + 0x64); return struct.unpack("<I", f.read(4))[0]

def shared_flag(img, on):
    if not on: return gx["unshare_flag_off"](img)
    with open(img, "r+b") as f:
        f.seek(1024); sb = bytearray(f.read(1024))
        ro = struct.unpack_from("<I", sb, 0x64)[0] | 0x4000
        struct.pack_into("<I", sb, 0x64, ro)
        if ro & 0x400:
            crc = 0xFFFFFFFF
            for b in sb[:0x3FC]:
                crc ^= b
                for _ in range(8): crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
            struct.pack_into("<I", sb, 0x3FC, crc)
        f.seek(1024); f.write(sb)

def carve(disk, name, out):
    with open(disk, "rb") as f, open(out, "wb") as o:
        base, size = pv["find_partition"](f, name)
        f.seek(base); left = size
        while left:
            b = f.read(min(left, 1 << 22)); o.write(b); left -= len(b)
    return base

def put_back(disk, base, img):
    with open(disk, "r+b") as f, open(img, "rb") as s:
        f.seek(base); shutil.copyfileobj(s, f, 1 << 22)

def label(img, path, out):
    dfs(img, "ea_get -f %s %s security.selinux" % (out, path))
    if not os.path.isfile(out) or not os.path.getsize(out): sys.exit("no SELinux label on %s; nothing was changed" % path)

def exists(img, path):
    return "Inode:" in run("debugfs", "-R", "stat " + path, img).stdout

def main():
    if len(sys.argv) != 3: sys.exit(__doc__)
    disk, product = sys.argv[1:]
    work = tempfile.mkdtemp(); j = lambda n: os.path.join(work, n)

    found = {}
    with open(product, "rb") as f:
        fs = pv["Ext4"](f, 0)
        for name in ("bootanimation.zip", "bootanimation-dark.zip"):
            try: found[name] = fs.read(fs.inode(fs.lookup("/media/" + name)))
            except FileNotFoundError: pass
    if not found: sys.exit("no /media/bootanimation*.zip in %s; nothing was changed" % product)
    for name, data in found.items():
        print("found %s (%.1f MB)" % (name, len(data) / 1e6))
        with open(j(name), "wb") as o: o.write(data)

    vimg, simg = j("vendor.img"), j("system.img")
    vbase = carve(disk, "vendor_a", vimg)
    if flags(vimg) & 0x4000: sys.exit("run install_gfx.py first; nothing was changed")
    sbase = carve(disk, "system_a", simg)

    # vendor: the files
    label(vimg, "/etc/vintf/manifest.xml", j("vlabel"))
    cmds = ([] if exists(vimg, "/media") else ["mkdir /media"]) + ["sif /media mode 040755", "ea_set -f %s /media security.selinux" % j("vlabel"), "cd /media"]
    for name in found:
        cmds += ["rm " + name, "write %s %s" % (j(name), name), "sif %s mode 0100644" % name,
                 "sif %s uid 0" % name, "sif %s gid 0" % name, "ea_set -f %s %s security.selinux" % (j("vlabel"), name)]
    dfs(vimg, *cmds, write=True)  # mkdir/rm complain on a first/second run; the comparison is the check
    for name, data in found.items():
        dfs(vimg, "dump /media/%s %s" % (name, j("check")))
        if not os.path.isfile(j("check")) or open(j("check"), "rb").read() != data:
            sys.exit("could not write %s to vendor; disk.bin was not changed" % name)
        os.remove(j("check"))
    run("e2fsck", "-fn", vimg)

    # system: one link. A short link takes no data block, so the shared-blocks layout stays as it is.
    label(simg, "/product", j("slabel"))
    if not exists(simg, "/product/media"):
        shared = flags(simg) & 0x4000
        if shared: shared_flag(simg, False)
        dfs(simg, "symlink /product/media /vendor/media", "ea_set -f %s /product/media security.selinux" % j("slabel"), write=True)
        if shared: shared_flag(simg, True)
    out = run("debugfs", "-R", "stat /product/media", simg).stdout
    if 'Fast link dest: "/vendor/media"' not in out: sys.exit("could not create the link in system (no free inode?); disk.bin was not changed")

    put_back(disk, vbase, vimg); put_back(disk, sbase, simg)
    shutil.rmtree(work)
    print("done: boot animation installed")

main()
