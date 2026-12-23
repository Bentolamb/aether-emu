#!/usr/bin/env python3
"""Put the software KeyMint from keymint.zip into vendor_a of disk.bin, IN PLACE.

  python install_keymint.py out\\disk.bin keymint.zip      (needs patch_vendor.py next to it)

The binary takes the place of the Trusty KeyMint service (same path, so same SELinux label,
and the vendor VINTF already declares its four interfaces). It is bigger than the old file, so
it takes over the disk blocks of firmware blobs and of services that are disabled.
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

    def fs_seed(self, sb):
        if struct.unpack_from("<I", sb, 0x60)[0] & 0x2000: return struct.unpack_from("<I", sb, 0x270)[0]
        return crc32c(sb[0x68:0x78])

    def block_csum(self, data):
        c = crc32c(struct.pack("<I", self.num), self.fs_seed(self.fs.rd(1024, 1024)))
        return crc32c(data, crc32c(bytes(self.raw[0x64:0x68]), c))

    def save(self):
        r, fs = self.raw, self.fs
        sb = fs.rd(1024, 1024)
        if struct.unpack_from("<I", sb, 0x64)[0] & 0x400:  # metadata_csum
            seed = self.fs_seed(sb)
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

# Binaries of services patch_initrc.py already stops from starting: their contents are never read.
DEAD = ["/bin/hw/citadeld", "/bin/hw/android.hardware.weaver-service.citadel",
        "/bin/hw/android.hardware.oemlock-service.citadel", "/bin/hw/android.hardware.authsecret-service.citadel",
        "/bin/hw/android.hardware.security.keymint-service.citadel",
        "/bin/hw/android.hardware.security.secretkeeper.trusty", "/bin/hw/android.hardware.usb-service",
        "/bin/hw/android.hardware.thermal-service.pixel",
        "/bin/hw/android.hardware.neuralnetworks@service-darwinn-aidl"]

def pick_blocks(fs, need_blocks, keep):
    """Physical blocks taken from unused files, plus the inodes that give them up."""
    everything = dict(files_under(fs, ""))
    owners = {}
    blocks_of = {}
    for num in set(everything.values()) | {keep}:
        ino = fs.inode(num)
        if not ino["flags"] & 0x80000: continue
        blocks_of[num] = [p for _, n, pb in fs.ext_of(ino) for p in range(pb, pb + n)]
        for b in blocks_of[num]: owners[b] = owners.get(b, 0) + 1
    firmware = [p for p in everything if p.startswith("/firmware/")]
    cands = [p for p in firmware + DEAD if p in everything and everything[p] in blocks_of and everything[p] != keep]
    cands.sort(key=lambda p: len(blocks_of[everything[p]]), reverse=True)
    got, donors = [], []
    for path in cands:
        num = everything[path]
        free = [b for b in blocks_of[num] if owners[b] == 1]  # never a block another file shares
        if not free or num in donors: continue
        got += free; donors.append(num)
        print("  using %s (%d KB)" % (path, len(free) * fs.bs // 1024))
        if len(got) >= need_blocks: return got[:need_blocks], donors
    big = sorted(((len(blocks_of[n]) * fs.bs // 1024, p) for p, n in everything.items() if n in blocks_of), reverse=True)
    print("\nOnly %d of %d KB found. Largest files in vendor (send me this list):" %
          (len(got) * fs.bs // 1024, need_blocks * fs.bs // 1024))
    for kb, p in big[:30]: print("  %7d KB  %s" % (kb, p))
    sys.exit("nothing was changed")

def extents(blocks):
    out = []
    for logical, phys in enumerate(blocks):
        if out and out[-1][2] + out[-1][1] == phys and out[-1][1] < 32768: out[-1][1] += 1
        else: out.append([logical, 1, phys])
    return out

def pack_extent(e):
    return struct.pack("<IHHI", e[0], e[1], e[2] >> 32, e[2] & 0xFFFFFFFF)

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
            used = (len(new) + fs.bs - 1) // fs.bs
            # one spare block in case the extent list needs its own block
            targets, donors = pick_blocks(fs, used + 1, exe_num)
            targets.sort()
            spare, targets = targets[-1], targets[:-1]
            for i, block in enumerate(targets):
                fs.wr(block * fs.bs, new[i * fs.bs:(i + 1) * fs.bs].ljust(fs.bs, b"\0"))
            ex = extents(targets)
            exe = Inode(fs, exe_num)
            if len(ex) <= 4:
                tree = struct.pack("<HHHHI", 0xF30A, len(ex), 4, 0, 0) + b"".join(map(pack_extent, ex))
                meta = 0
            else:  # one index entry in the inode, the extents in a leaf block
                room = (fs.bs - 16) // 12
                assert len(ex) <= room
                leaf = struct.pack("<HHHHI", 0xF30A, len(ex), room, 0, 0) + b"".join(map(pack_extent, ex))
                leaf = leaf.ljust(12 + 12 * room, b"\0")
                leaf = (leaf + struct.pack("<I", exe.block_csum(leaf))).ljust(fs.bs, b"\0")
                fs.wr(spare * fs.bs, leaf)
                tree = struct.pack("<HHHHIIIHH", 0xF30A, 1, 4, 1, 0, 0, spare & 0xFFFFFFFF, spare >> 32, 0)
                meta = 1
            exe.set_data(tree.ljust(60, b"\0"), len(new), used + meta); exe.save()
            for num in donors:
                donor = Inode(fs, num)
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
