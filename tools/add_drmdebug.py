#!/usr/bin/env python3
"""Make the kernel say why it rejects a screen setup. Diagnostic only. Run in WSL, after install_gfx.py.

  python3 add_drmdebug.py /mnt/c/Users/bento/out/disk.bin          add it
  python3 add_drmdebug.py /mnt/c/Users/bento/out/disk.bin --off    remove it

Adds /vendor/etc/init/aether_drmdebug.rc. Needs install_gfx.py and patch_vendor.py next to it. Safe to run again.
"""
import os, shutil, struct, sys, tempfile

here = os.path.dirname(os.path.abspath(__file__))
gx = {"__file__": os.path.join(here, "install_gfx.py"), "__name__": "gx"}
exec(open(gx["__file__"], encoding="utf-8").read().split("\ndef main():")[0], gx)
pv, dfs, run = gx["pv"], gx["dfs"], gx["run"]

RC = b"""on early-init
    write /sys/module/drm/parameters/debug 0x14
    write /proc/sys/kernel/printk 8

on late-fs
    write /sys/module/drm/parameters/debug 0x14
    write /proc/sys/kernel/printk 8
"""
LIKE = "/etc/init/android.hardware.graphics.allocator2-aidl-service.rc"

def main():
    off = sys.argv[2:] == ["--off"]
    if len(sys.argv) != (3 if off else 2): sys.exit(__doc__)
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

    dfs(img, "ea_get -f %s %s security.selinux" % (j("label"), LIKE))
    if not os.path.isfile(j("label")) or not os.path.getsize(j("label")): sys.exit("no SELinux label to copy; nothing was changed")
    if off:
        dfs(img, "cd /etc/init", "rm aether_drmdebug.rc", write=True)
        dfs(img, "dump /etc/init/aether_drmdebug.rc " + j("check"))
        if os.path.isfile(j("check")) and os.path.getsize(j("check")): sys.exit("could not remove the file; disk.bin was not changed")
    else:
        with open(j("rc"), "wb") as o: o.write(RC)
        dfs(img, "cd /etc/init", "rm aether_drmdebug.rc", "write %s aether_drmdebug.rc" % j("rc"), "sif aether_drmdebug.rc mode 0100644",
            "sif aether_drmdebug.rc uid 0", "sif aether_drmdebug.rc gid 0", "ea_set -f %s aether_drmdebug.rc security.selinux" % j("label"), write=True)
        dfs(img, "dump /etc/init/aether_drmdebug.rc " + j("check"))
        if not os.path.isfile(j("check")) or open(j("check"), "rb").read() != RC: sys.exit("could not write the file; disk.bin was not changed")
    run("e2fsck", "-fn", img)

    with open(disk, "r+b") as f, open(img, "rb") as s:
        f.seek(base); shutil.copyfileobj(s, f, 1 << 22)
    shutil.rmtree(work)
    print("done: removed" if off else "done: the kernel will print screen setup errors on the console")

main()
