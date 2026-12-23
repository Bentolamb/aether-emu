#!/usr/bin/env python3
"""Put the software KeyMint from keymint.zip into vendor_a of disk.bin, IN PLACE.

  python install_keymint.py out\\disk.bin keymint.zip      (needs patch_vendor.py next to it)

The binary takes the place of the Trusty KeyMint service (same path, so same SELinux label,
and the vendor VINTF already declares its four interfaces). It is bigger than the old file, so
it takes over the disk blocks of the largest suitable firmware blob: no driver here loads those.
Safe to run twice.
"""
import os, struct, sys, zipfile

EXE = "/bin/hw/android.hardware.security.keymint-service.trusty"
RC = "/etc/init/android.hardware.security.keymint-service.trusty.rc"
NEW = "bin/hw/android.hardware.security.keymint-service.nonsecure"

here = os.path.dirname(os.path.abspath(__file__))
ns = {}
exec(open(os.path.join(here, "patch_vendor.py"), encoding="utf-8").read().split("def main")[0], ns)
Ext4, find_partition = ns["Ext4"], ns["find_partition"]

TAB = []
for i in range(256):
    c = i
    for _ in range(8): c = (c >> 1) ^ (0x82F63B78 if c & 1 else 0)
    TAB.append(c)

def crc32c(data, crc=0xFFFFFFFF):
    for b in data: crc = TAB[(crc ^ b) & 255] ^ (crc >> 8)
    return crc

class Inode:
    def __init__(self, fs, num):
        g, idx = divmod(num - 1, fs.ipg)
        self.fs, self.num, self.off = fs, num, fs.itab(g) * fs.bs + idx * fs.isz
        self.raw = bytearray(fs.rd(self.off, fs.isz))
        self.info = fs.parse_inode(bytes(self.raw))

    def set_data(self, iblock, size, data_blocks):
        r, fs = self.raw, self.fs
        r[0x28:0x28 + 60] = iblock
        struct.pack_into("<I", r, 4, size & 0xFFFFFFFF); struct.pack_into("<I", r, 0x6C, size >> 32)
        xattr_block = struct.unpack_from("<I", r, 0x68)[0] != 0
        struct.pack_into("<I", r, 0x1C, (data_blocks + xattr_block) * (fs.bs // 512))

    def save(self):
        r, fs = self.raw, self.fs
        sb = fs.rd(1024, 1024)
        if struct.unpack_from("<I", sb, 0x64)[0] & 0x400:  # metadata_csum
            if struct.unpack_from("<I", sb, 0x60)[0] & 0x2000: seed = struct.unpack_from("<I", sb, 0x270)[0]
            else: seed = crc32c(sb[0x68:0x78])
            wide = fs.isz > 128 and struct.unpack_from("<H", r, 0x80)[0] >= 4
            r[0x7C:0x7E] = b"\0\0"
            if wide: r[0x82:0x84] = b"\0\0"
            c = crc32c(struct.pack("<I", self.num), seed)
            c = crc32c(bytes(r[0x64:0x68]), c)
            c = crc32c(r, c)
            struct.pack_into("<H", r, 0x7C, c & 0xFFFF)
            if wide: struct.pack_into("<H", r, 0x82, c >> 16)
        fs.wr(self.off, bytes(r))

def files_under(fs, path):
    for name, num, _ in list(fs.dir_entries(fs.inode(fs.lookup(path)))):
        name = name.decode(errors="replace")
        if name in (".", ".."): continue
        kind = fs.inode(num)["mode"] & 0xF000
        if kind == 0x4000: yield from files_under(fs, path + "/" + name)
        elif kind == 0x8000: yield path + "/" + name, num

def pick_donor(fs, need):
    found = []
    for path, num in files_under(fs, "/firmware"):
        ino = fs.inode(num)
        if not ino["flags"] & 0x80000 or struct.unpack_from("<H", ino["iblock"], 6)[0] != 0: continue
        ex = fs.ext_of(ino)
        blocks = sum(n for _, n, _ in ex)
        # must be a plain file without holes, big enough
        if blocks * fs.bs >= need and all(lb == sum(n for _, n, _ in ex[:i]) for i, (lb, _, _) in enumerate(ex)):
            found.append((blocks, path, num, ex))
    for blocks, path, num, ex in sorted(found, reverse=True):
        targets = [p for _, n, pb in ex for p in range(pb, pb + n)]
        if fs.block_users(set(targets)) == {num}: return path, num, blocks, targets
    sys.exit("no unshared firmware file of at least %d bytes; nothing was changed" % need)

def main():
    if len(sys.argv) != 3: sys.exit(__doc__)
    with zipfile.ZipFile(sys.argv[2]) as z: new = z.read(NEW)
    with open(sys.argv[1], "r+b") as f:
        base, _ = find_partition(f, "vendor_a")
        fs = Ext4(f, base)
        try: fs.lookup("/lib64/libcrypto.so")
        except FileNotFoundError: sys.exit("vendor has no /lib64/libcrypto.so, send me this line; nothing was changed")
        exe_num = fs.lookup(EXE)
        if fs.read(fs.inode(exe_num)) == new:
            print("binary already installed")
        else:
            path, num, blocks, targets = pick_donor(fs, len(new))
            print("using the space of %s (%d bytes)" % (path, blocks * fs.bs))
            for i, block in enumerate(targets):
                fs.wr(block * fs.bs, new[i * fs.bs:(i + 1) * fs.bs].ljust(fs.bs, b"\0"))
            donor, exe = Inode(fs, num), Inode(fs, exe_num)
            # keep only as many blocks as the binary needs (e2fsck wants size and extents to agree)
            used = (len(new) + fs.bs - 1) // fs.bs
            tree, entries = bytearray(donor.info["iblock"]), 0
            for i, (lb, ln, pb) in enumerate(fs.ext_of(donor.info)):
                if lb >= used: break
                struct.pack_into("<IHHI", tree, 12 + 12 * i, lb, min(ln, used - lb), pb >> 32, pb & 0xFFFFFFFF)
                entries += 1
            struct.pack_into("<H", tree, 2, entries)
            exe.set_data(bytes(tree), len(new), used); exe.save()
            donor.set_data(struct.pack("<HHHHI", 0xF30A, 0, 4, 0, 0).ljust(60, b"\0"), 0, 0); donor.save()
            print("installed %d bytes at %s" % (len(new), EXE))
        # let init start it again
        ino = fs.inode(fs.lookup(RC))
        text = fs.read(ino)
        if b"class xarly_hal" in text:
            (lb, _, pb), = fs.ext_of(ino)
            fs.wr(pb * fs.bs, text.replace(b"class xarly_hal", b"class early_hal"))
            print("service re-enabled")
        f.flush()
        assert fs.read(fs.inode(exe_num)) == new
        print("done")

main()
