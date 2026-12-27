#!/usr/bin/env python3
"""Give Android the ART settings that live on the product partition, which this disk does not have. Run in WSL,
after install_gfx.py (run it again whenever you rerun install_gfx.py).

  python3 add_art_props.py /mnt/c/Users/bento/out/disk.bin /mnt/c/.../product.img

Without ro.dalvik.vm.enable_uffd_gc=true, ART picks a different garbage collector than the one Android's
precompiled code was built for, rejects that code ("read barrier state mismatch") and interprets everything.
Copies the dalvik.vm lines of /product/etc/build.prop into /vendor/build.prop.
Needs install_gfx.py and patch_vendor.py next to it. Safe to run again.
"""
import os, shutil, struct, sys, tempfile

here = os.path.dirname(os.path.abspath(__file__))
gx = {"__file__": os.path.join(here, "install_gfx.py"), "__name__": "gx"}
exec(open(gx["__file__"], encoding="utf-8").read().split("\ndef main():")[0], gx)
pv, dfs, run = gx["pv"], gx["dfs"], gx["run"]
MARK = "# Aether ART settings (from product)\n"
NEEDED = "ro.dalvik.vm.enable_uffd_gc"

def main():
    if len(sys.argv) != 3: sys.exit(__doc__)
    disk, product = sys.argv[1:]
    props = {}
    with open(product, "rb") as f:
        fs = pv["Ext4"](f, 0)
        for line in fs.read(fs.inode(fs.lookup("/etc/build.prop"))).decode("utf-8", "replace").splitlines():
            key, eq, value = line.strip().partition("=")
            if eq and key.startswith(("ro.dalvik.vm.", "dalvik.vm.")): props[key] = value
    if NEEDED not in props: print("note: product.img does not set %s; setting it to true anyway" % NEEDED)
    props.setdefault(NEEDED, "true")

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

    dfs(img, "ea_get -f %s /build.prop security.selinux" % j("label"), "dump /build.prop " + j("old"))
    if not os.path.isfile(j("label")) or not os.path.getsize(j("label")) or not os.path.isfile(j("old")):
        sys.exit("cannot read /vendor/build.prop; nothing was changed")
    text = open(j("old"), encoding="utf-8", errors="surrogateescape").read().split(MARK)[0].rstrip("\n") + "\n"
    have = {l.split("=")[0].strip() for l in text.splitlines()}
    add = {k: v for k, v in props.items() if k not in have}
    text += MARK + "".join("%s=%s\n" % kv for kv in add.items())
    with open(j("new"), "w", encoding="utf-8", errors="surrogateescape", newline="") as o: o.write(text)
    dfs(img, "rm /build.prop", "write %s /build.prop" % j("new"), "sif /build.prop mode 0100600",
        "sif /build.prop uid 0", "sif /build.prop gid 0", "ea_set -f %s /build.prop security.selinux" % j("label"), write=True)
    dfs(img, "dump /build.prop " + j("check"))
    if not os.path.isfile(j("check")) or open(j("check"), "rb").read() != open(j("new"), "rb").read():
        sys.exit("could not write build.prop; disk.bin was not changed")
    run("e2fsck", "-fn", img)

    with open(disk, "r+b") as f, open(img, "rb") as s:
        f.seek(base); shutil.copyfileobj(s, f, 1 << 22)
    shutil.rmtree(work)
    for kv in add.items(): print("  %s=%s" % kv)
    print("done: added %d settings" % len(add))

main()
