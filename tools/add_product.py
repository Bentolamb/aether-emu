#!/usr/bin/env python3
"""Add a trimmed copy of the Pixel Tablet product partition to an Aether disk. Run in WSL with sudo.

  sudo python3 add_product.py disk.bin product.img aether.dtb initrd.cpio

Run it on the files you boot now (after install_gfx.py, add_art_props.py, drop_lights.py). The originals are
not changed; it writes disk_product.bin, aether_product.dtb and initrd_product.cpio next to disk.bin.
Keeps: settings, overlays, fonts, media, WebView, TrichromeLibrary, the keyboard, SetupWizard and Play services.
Needs patch_vendor.py and build_disk.py next to it, about 8 GB free in WSL, and e2fsprogs.
Add --keep-apex to keep every APEX in /product/apex, not only Play services.
"""
import gzip, os, shutil, struct, subprocess, sys, tempfile, uuid, zlib

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import build_disk, patch_vendor as pv

KEEP = {"app": ("WebViewGoogle", "TrichromeLibrary", "LatinIMEGooglePrebuilt"),
        "priv-app": ("SetupWizard", "PrebuiltGmsCore")}
DROP = ["tts", "wallpaper", "usr/srec", "etc/ambient"]
DISK_BASE, LIMIT = 0x60000000, 0x40000000 + (8 << 30)   # the core is built with an 8 GB maximum
SS = 512

def run(*cmd, ok=(0,)):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if r.returncode not in ok: sys.exit("%s failed (%d):\n%s" % (cmd[0], r.returncode, (r.stdout + r.stderr)[-3000:]))

def trim_product(src, work, keep_apex):
    img, mnt = os.path.join(work, "product.img"), os.path.join(work, "mnt")
    print("copying product.img")
    shutil.copyfile(src, img)
    with open(img, "r+b") as f:
        f.seek(1024); sb = bytearray(f.read(1024))
        ro = struct.unpack_from("<I", sb, 0x64)[0]
        if ro & 0x4000:                    # shared_blocks: clear it so each file can get its own blocks
            struct.pack_into("<I", sb, 0x64, ro & ~0x4000)
            if ro & 0x400:
                crc = 0xFFFFFFFF
                for b in sb[:0x3FC]:
                    crc ^= b
                    for _ in range(8): crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
                struct.pack_into("<I", sb, 0x3FC, crc)
            f.seek(1024); f.write(sb)
    with open(img, "r+b") as f: f.truncate(os.path.getsize(img) + (1 << 30))
    run("resize2fs", "-f", img)
    print("giving every file its own blocks (takes a few minutes)")
    run("e2fsck", "-fy", img, ok=(0, 1))
    os.mkdir(mnt)
    run("mount", "-o", "loop,rw", img, mnt)
    try:
        for top, names in KEEP.items():
            d = os.path.join(mnt, top); seen = set()
            for n in os.listdir(d):
                hit = [k for k in names if n.startswith(k) and not n.endswith("-Stub")]   # stubs not needed: unpack() below
                if hit: seen.update(hit)
                else: shutil.rmtree(os.path.join(d, n))
            for k in names:
                if k not in seen: print("warning: no %s/%s* in product.img" % (top, k))
        unpack(mnt)
        for p in DROP:
            full = os.path.join(mnt, p)
            if os.path.isdir(full):
                for n in os.listdir(full):
                    x = os.path.join(full, n)
                    shutil.rmtree(x) if os.path.isdir(x) and not os.path.islink(x) else os.remove(x)
        apex = os.path.join(mnt, "apex")     # Play services itself lives here
        if os.path.isdir(apex) and not keep_apex:
            for n in os.listdir(apex):
                if not n.startswith("com.google.android.gmssystem"): os.remove(os.path.join(apex, n))
        if not any(n.startswith("com.google.android.gmssystem") for n in (os.listdir(apex) if os.path.isdir(apex) else [])):
            print("warning: no Play services APEX in product.img")
        print("what is in it (MB):")
        subprocess.run("du -xsm * app/* priv-app/* | sort -rn | head -20", shell=True, cwd=mnt)
    finally:
        run("umount", mnt)
    print("rebuilding it compactly")
    small = os.path.join(work, "small.img")
    out = os.path.join(work, "mnt2"); os.mkdir(out)
    run("mount", "-o", "loop,ro", img, mnt)
    try:
        used = sum(os.lstat(os.path.join(d, n)).st_blocks * 512 for d, ds, fs in os.walk(mnt) for n in ds + fs)
        with open(small, "wb") as f: f.truncate((used * 110 // 100 + (48 << 20)) >> 20 << 20)
        run("mkfs.ext4", "-q", "-F", "-b", "4096", "-m", "0", "-O", "^has_journal", "-L", "product", small)
        run("mount", "-o", "loop,rw", small, out)
        try:
            copy_tree(mnt, out)
        finally:
            run("umount", out)
    finally:
        run("umount", mnt)
    run("e2fsck", "-fn", small)
    os.remove(img)
    img = small
    return img

def copy_meta(src, dst):
    st = os.lstat(src)
    os.chown(dst, st.st_uid, st.st_gid, follow_symlinks=False)
    if not os.path.islink(src): os.chmod(dst, st.st_mode & 0o7777)
    for name in os.listxattr(src, follow_symlinks=False):     # SELinux labels live here
        os.setxattr(dst, name, os.getxattr(src, name, follow_symlinks=False), follow_symlinks=False)
    os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns), follow_symlinks=False)

def copy_tree(src, dst):
    for name in os.listdir(src):
        if name == "lost+found": continue
        a, b = os.path.join(src, name), os.path.join(dst, name)
        if os.path.islink(a): os.symlink(os.readlink(a), b); copy_meta(a, b)
        elif os.path.isdir(a): os.mkdir(b); copy_tree(a, b)
        else: shutil.copyfile(a, b); copy_meta(a, b)
    copy_meta(src, dst)

def unpack(mnt):
    """Unpack X.apk.gz here, so the guest does not have to do it (slowly, into /data) at first boot."""
    for d, _, files in os.walk(os.path.join(mnt, "app")):
        for n in files:
            if not n.endswith(".apk.gz"): continue
            src, dst = os.path.join(d, n), os.path.join(d, n[:-3])
            with gzip.open(src, "rb") as f, open(dst, "wb") as g: shutil.copyfileobj(f, g, 1 << 22)
            copy_meta(src, dst); os.remove(src)

def append_partition(disk, img, name="product_a"):
    with open(disk, "r+b") as f:
        f.seek(SS); head = bytearray(f.read(92))
        if head[:8] != b"EFI PART": sys.exit("no GPT in disk.bin")
        lba, count, esize = struct.unpack_from("<QII", head, 72)
        f.seek(lba * SS); ents = bytearray(f.read(count * esize))
        last, free = 0, None
        for i in range(count):
            e = ents[i * esize:(i + 1) * esize]
            if e[:16] == bytes(16):
                if free is None: free = i
                continue
            if e[56:128].decode("utf-16le").rstrip("\0") == name: sys.exit("this disk already has " + name)
            last = max(last, struct.unpack_from("<Q", e, 40)[0])
        start = (last + 2048) // 2048 * 2048
        sectors = ((os.path.getsize(img) + SS - 1) // SS + 2047) // 2048 * 2048
        total = (start + sectors + 2048 + 33 + 4095) // 4096 * 4096
        f.truncate(start * SS); f.truncate(total * SS)
        f.seek(start * SS)
        with open(img, "rb") as s: shutil.copyfileobj(s, f, 1 << 22)
        ents[free * esize:(free + 1) * esize] = (uuid.UUID("0FC63DAF-8483-4772-8E79-3D69D8477DE4").bytes_le
            + uuid.uuid4().bytes_le + struct.pack("<QQQ", start, start + sectors - 1, 0)
            + name.encode("utf-16le").ljust(72, b"\0")).ljust(esize, b"\0")
        def header(cur, other, table):
            h = bytearray(head)
            struct.pack_into("<QQ", h, 24, cur, other); struct.pack_into("<Q", h, 48, total - 34)
            struct.pack_into("<Q", h, 72, table); struct.pack_into("<I", h, 88, zlib.crc32(bytes(ents)))
            struct.pack_into("<I", h, 16, 0); struct.pack_into("<I", h, 16, zlib.crc32(bytes(h)))
            return bytes(h).ljust(SS, b"\0")
        f.seek(454); f.write(struct.pack("<II", 1, total - 1))
        f.seek(SS); f.write(header(1, total - 1, 2)); f.seek(2 * SS); f.write(ents)
        f.seek((total - 33) * SS); f.write(ents)
        f.seek((total - 1) * SS); f.write(header(total - 1, 1, total - 33))
    return total * SS

def mount_in_vendor(disk):
    """Second-stage fstab gets /product, and init checks the product SELinux hash again."""
    with open(disk, "r+b") as f:
        base, size = pv.find_partition(f, "vendor_a")
        fs = pv.Ext4(f, base)
        ino = fs.inode(fs.lookup("/etc/fstab.gs201"))
        new = pv.aether_fstab(True)
        if len(new) > ino["size"]: sys.exit("fstab does not fit")
        data = new + b"\n" * (ino["size"] - len(new))
        for lb, ln, pb in sorted(fs.ext_of(ino)):
            n = min(ln * fs.bs, ino["size"] - lb * fs.bs)
            if n > 0: fs.wr(pb * fs.bs, data[lb * fs.bs:lb * fs.bs + n])
        f.flush()
        old, want = pv.HASH_NAME[:-1] + b"X", pv.HASH_NAME
        pos, tail, hits = 0, b"", 0
        while pos < size:
            f.seek(base + pos); chunk = f.read(min(1 << 24, size - pos))
            buf = tail + chunk; at = base + pos - len(tail)
            i = buf.find(old)
            while i >= 0:
                f.seek(at + i); f.write(want); hits += 1; i = buf.find(old, i + 1)
            pos += len(chunk); tail = buf[-len(old) + 1:]
        if not hits: print("warning: the renamed product hash was not found; send me this output")

def patch_dtb(src, dst, disk_size, initrd_len):
    d = bytearray(open(src, "rb").read())
    if d[:4] != b"\xd0\x0d\xfe\xed": sys.exit(src + " is not a DTB")
    pos, strings = struct.unpack_from(">II", d, 8)
    node, start, done, high_at = "", None, set(), None
    while True:
        tok = struct.unpack_from(">I", d, pos)[0]; pos += 4
        if tok == 1:
            end = d.index(0, pos); node = d[pos:end].decode(); pos = (end + 4) & ~3
        elif tok == 3:
            n, off = struct.unpack_from(">II", d, pos); pos += 8
            name = d[strings + off:d.index(0, strings + off)].decode()
            if node.startswith("pmem@") and name == "reg" and n == 16:
                struct.pack_into(">Q", d, pos + 8, disk_size); done.add("pmem")
            if node.startswith("memory@") and name == "reg" and n == 32: high_at = pos + 16
            if name == "linux,initrd-start": start = int.from_bytes(d[pos:pos + n], "big")
            if name == "linux,initrd-end" and start is not None:
                d[pos:pos + n] = (start + initrd_len).to_bytes(n, "big"); done.add("initrd")
            pos = (pos + n + 3) & ~3
        elif tok == 9: break
    if "pmem" not in done: sys.exit("no pmem node in the DTB; use the aether.dtb you boot with")
    if high_at:                            # second RAM bank: keep it above the disk
        old, size = struct.unpack_from(">QQ", d, high_at)
        base = max(old, (DISK_BASE + disk_size + 0x7FFFFFF) & ~0x7FFFFFF)
        if base + size > LIMIT: sys.exit("disk plus RAM would pass the core's 8 GB; send me this message")
        struct.pack_into(">Q", d, high_at, base)
        print("second RAM bank: %#x -> %#x; the core now allocates %d MB" % (old, base, (base + size - 0x40000000) >> 20))
    elif DISK_BASE + disk_size > LIMIT: sys.exit("disk too large")
    open(dst, "wb").write(d)

def main():
    args = [a for a in sys.argv[1:] if a != "--keep-apex"]
    if len(args) != 4: sys.exit(__doc__)
    disk, product, dtb, initrd = args
    if os.geteuid() != 0: sys.exit("run with sudo (it mounts the product image)")
    for t in ("e2fsck", "resize2fs", "mount"):
        if not shutil.which(t): sys.exit(t + " not found (sudo apt install e2fsprogs)")
    if open(initrd, "rb").read(6) != b"070701": sys.exit(initrd + " is not an uncompressed cpio")
    out = os.path.dirname(os.path.abspath(disk))
    ndisk, ndtb, nrd = (os.path.join(out, n) for n in ("disk_product.bin", "aether_product.dtb", "initrd_product.cpio"))
    work = tempfile.mkdtemp(dir=os.environ.get("TMPDIR", "/var/tmp"))   # /tmp is often RAM-backed
    img = trim_product(product, work, "--keep-apex" in sys.argv)
    print("product partition: %d MB" % (os.path.getsize(img) >> 20))
    print("building disk_product.bin")
    shutil.copyfile(disk, ndisk)
    size = append_partition(ndisk, img)
    mount_in_vendor(ndisk)
    build_disk.patch_cpio(initrd, nrd, "system/etc/fstab.gs201", pv.aether_fstab(True))
    patch_dtb(dtb, ndtb, size, os.path.getsize(nrd))
    shutil.rmtree(work)
    print("done. disk %d MB. Boot with disk_product.bin, aether_product.dtb and initrd_product.cpio" % (size >> 20))

if __name__ == "__main__":
    main()
