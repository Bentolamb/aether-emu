#!/usr/bin/env python3
"""Give Android's watchdog and other timeouts 10x longer, as Android allows for slow emulators. Run in WSL.

  python3 add_timeout.py /mnt/c/Users/bento/out/disk.bin

Sets ro.hw_timeout_multiplier in vendor/build.prop. Needs install_gfx.py and patch_vendor.py next to it,
and install_gfx.py must have been run on the disk. Safe to run again.
"""
import os, shutil, struct, sys, tempfile

here = os.path.dirname(os.path.abspath(__file__))
gx = {"__file__": os.path.join(here, "install_gfx.py"), "__name__": "gx"}
exec(open(gx["__file__"], encoding="utf-8").read().split("\ndef main():")[0], gx)
pv, dfs, run = gx["pv"], gx["dfs"], gx["run"]
PROP, VALUE = "ro.hw_timeout_multiplier", "10"

def main():
    if len(sys.argv) != 2: sys.exit(__doc__)
    disk = sys.argv[1]
    work = tempfile.mkdtemp(); j = lambda n: os.path.join(work, n)
    img = j("vendor.img")
    with open(disk, "rb") as f:
        base, size = pv["find_partition"](f, "vendor_a")
        f.seek(base)
        with open(img, "wb") as o:
            left = size
            while left:
                b = f.read(min(left, 1 << 22)); o.write(b); left -= len(b)
    with open(img, "rb") as f:
        f.seek(1024 + 0x64)
        if struct.unpack("<I", f.read(4))[0] & 0x4000: sys.exit("run install_gfx.py first; nothing was changed")

    dfs(img, "dump /build.prop " + j("prop"), "ea_get -f %s /build.prop security.selinux" % j("label"))
    for n in ("prop", "label"):
        if not os.path.isfile(j(n)) or not os.path.getsize(j(n)): sys.exit("cannot read /build.prop; nothing was changed")
    old = open(j("prop"), "rb").read()
    lines = [l for l in old.splitlines(True) if l.split(b"=")[0].strip() != PROP.encode()]
    new = b"".join(lines).rstrip(b"\n") + ("\n%s=%s\n" % (PROP, VALUE)).encode()
    if new == old:
        shutil.rmtree(work); print("already set: %s=%s" % (PROP, VALUE)); return
    with open(j("new"), "wb") as o: o.write(new)
    dfs(img, "rm build.prop", "write %s build.prop" % j("new"), "sif build.prop mode 0100600", "sif build.prop uid 0",
        "sif build.prop gid 0", "ea_set -f %s build.prop security.selinux" % j("label"), write=True)
    dfs(img, "dump /build.prop " + j("check"), "ea_get -f %s /build.prop security.selinux" % j("lcheck"))
    same = lambda a, b: os.path.isfile(a) and open(a, "rb").read() == open(b, "rb").read()
    if not same(j("check"), j("new")) or not same(j("lcheck"), j("label")):
        sys.exit("could not write build.prop; disk.bin was not changed")
    run("e2fsck", "-fn", img)

    with open(disk, "r+b") as f, open(img, "rb") as s:
        f.seek(base); shutil.copyfileobj(s, f, 1 << 22)
    shutil.rmtree(work)
    print("done: %s=%s" % (PROP, VALUE))

main()
