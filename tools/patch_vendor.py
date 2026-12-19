#!/usr/bin/env python3
"""Patch the vendor partition inside an Aether disk.bin IN PLACE (pure Python, no WSL).

  python patch_vendor.py out/disk.bin [--with-product]

Two byte-level edits inside vendor_a (the factory image is ext4 'shared_blocks', so we do not use
any ext4 write support; we overwrite file data and one directory entry name in place):

 1. /etc/fstab.gs201 is replaced by the Aether fstab (ext4, no f2fs, no avb, no fscrypt) padded to
    the original length. Second-stage init reads this file for `mount_all --late` (/data).
 2. unless --with-product: /etc/selinux/precompiled_sepolicy.product_sepolicy_and_mapping.sha256
    is renamed (last char -> X). Init then skips the product hash check instead of falling back
    to compiling sepolicy on the device when /product is not mounted.
Safe to run twice.
"""
import struct, sys

PMEM_DEV = "60000000.pmem"
HASH_NAME = b"precompiled_sepolicy.product_sepolicy_and_mapping.sha256"

def aether_fstab(with_product):
    d = f"/dev/block/platform/{PMEM_DEV}/by-name"
    L = ["# Aether: raw ext4 partitions on a RAM-backed GPT disk (no avb, no dynamic partitions)"]
    for n, mp in (("system", "/system"), ("system_dlkm", "/system_dlkm"), ("system_ext", "/system_ext"),
                  ("product", "/product"), ("vendor", "/vendor"), ("vendor_dlkm", "/vendor_dlkm")):
        if n == "product" and not with_product: continue
        L.append(f"{d}/{n}_a {mp} ext4 noatime,ro wait,first_stage_mount")
    L.append(f"{d}/misc /misc emmc defaults wait")
    L.append(f"{d}/metadata /metadata ext4 noatime,nosuid,nodev wait,first_stage_mount")
    L.append(f"{d}/userdata /data ext4 noatime,nosuid,nodev latemount,wait")
    return ("\n".join(L) + "\n").encode()

class Ext4:
    def __init__(self, f, base):
        self.f, self.base = f, base
        sb = self.rd(1024, 1024)
        if struct.unpack_from("<H", sb, 0x38)[0] != 0xEF53: raise ValueError("vendor_a is not ext4")
        self.blocks = struct.unpack_from("<I", sb, 4)[0] | (struct.unpack_from("<I", sb, 0x150)[0] << 32)
        self.first_data = struct.unpack_from("<I", sb, 0x14)[0]
        self.bs = 1024 << struct.unpack_from("<I", sb, 0x18)[0]
        self.bpg = struct.unpack_from("<I", sb, 0x20)[0]
        self.ipg = struct.unpack_from("<I", sb, 0x28)[0]
        self.isz = struct.unpack_from("<H", sb, 0x58)[0]
        self.incompat = struct.unpack_from("<I", sb, 0x60)[0]
        self.dsz = struct.unpack_from("<H", sb, 0xFE)[0] if self.incompat & 0x80 else 32
        self.groups = (self.blocks - self.first_data + self.bpg - 1) // self.bpg

    def rd(self, off, n):
        self.f.seek(self.base + off); return self.f.read(n)

    def wr(self, off, data):
        self.f.seek(self.base + off); self.f.write(data)

    def itab(self, g):
        gd = self.rd((self.first_data + 1) * self.bs + g * self.dsz, self.dsz)
        t = struct.unpack_from("<I", gd, 8)[0]
        if self.dsz >= 64: t |= struct.unpack_from("<I", gd, 0x28)[0] << 32
        return t

    @staticmethod
    def parse_inode(raw):
        mode, = struct.unpack_from("<H", raw, 0)
        size = struct.unpack_from("<I", raw, 4)[0] | (struct.unpack_from("<I", raw, 0x6C)[0] << 32)
        flags, = struct.unpack_from("<I", raw, 0x20)
        links, = struct.unpack_from("<H", raw, 0x1A)
        return {"mode": mode, "size": size, "flags": flags, "links": links, "iblock": raw[0x28:0x28 + 60]}

    def inode(self, num):
        g, idx = divmod(num - 1, self.ipg)
        return self.parse_inode(self.rd(self.itab(g) * self.bs + idx * self.isz, self.isz))

    def extents(self, node, out):
        magic, entries, _, depth = struct.unpack_from("<HHHH", node, 0)
        if magic != 0xF30A: raise ValueError("bad extent header")
        for i in range(entries):
            e = node[12 + i * 12:24 + i * 12]
            if depth == 0:
                lb, ln, hi, lo = struct.unpack("<IHHI", e)
                out.append((lb, ln - 32768 if ln > 32768 else ln, (hi << 32) | lo))
            else:
                _, lo, hi, _ = struct.unpack("<IIHH", e)
                self.extents(self.rd(((hi << 32) | lo) * self.bs, self.bs), out)

    def ext_of(self, ino):
        if not ino["flags"] & 0x80000: raise ValueError("non-extent inode")
        out = []; self.extents(ino["iblock"], out); return out

    def read(self, ino):
        buf = bytearray(ino["size"])
        for lb, ln, pb in self.ext_of(ino):
            s = lb * self.bs
            if s >= len(buf): continue
            n = min(ln * self.bs, len(buf) - s)
            buf[s:s + n] = self.rd(pb * self.bs, n)
        return bytes(buf)

    def dir_entries(self, ino):
        """yield (name, inum, absolute byte offset of the name inside the image)"""
        for lb, ln, pb in self.ext_of(ino):
            for b in range(ln):
                base = (pb + b) * self.bs
                blk = self.rd(base, self.bs); p = 0
                while p + 8 <= len(blk):
                    inum, rl, nl, _ = struct.unpack_from("<IHBB", blk, p)
                    if rl < 8: break
                    if inum and nl: yield blk[p + 8:p + 8 + nl], inum, base + p + 8
                    p += rl

    def lookup(self, path):
        cur = 2
        for part in [p for p in path.split("/") if p]:
            for nm, inum, _ in self.dir_entries(self.inode(cur)):
                if nm.decode(errors="replace") == part: cur = inum; break
            else: raise FileNotFoundError(path)
        return cur

    def block_users(self, targets):
        """inode numbers whose extents touch any physical block in `targets` (detects shared_blocks dedup)"""
        users = set()
        for g in range(self.groups):
            tab = self.rd(self.itab(g) * self.bs, self.ipg * self.isz)
            for idx in range(self.ipg):
                raw = tab[idx * self.isz:(idx + 1) * self.isz]
                if len(raw) < 0x70: break
                mode = struct.unpack_from("<H", raw, 0)[0]
                if (mode & 0xF000) not in (0x8000, 0x4000) or struct.unpack_from("<H", raw, 0x1A)[0] == 0: continue
                ino = self.parse_inode(raw)
                if not ino["flags"] & 0x80000 or ino["flags"] & 0x10000000: continue
                try: ex = self.ext_of(ino)
                except Exception: continue
                for lb, ln, pb in ex:
                    if any(pb <= t < pb + ln for t in targets):
                        users.add(g * self.ipg + idx + 1); break
        return users

def find_partition(f, want):
    f.seek(512); h = f.read(92)
    if h[:8] != b"EFI PART": raise ValueError("no GPT in disk image")
    lba, n, sz = struct.unpack_from("<QII", h, 72)
    f.seek(lba * 512); ents = f.read(n * sz)
    for i in range(n):
        e = ents[i * sz:(i + 1) * sz]
        name = e[56:128].decode("utf-16le").rstrip("\0")
        if name == want:
            s, l = struct.unpack_from("<QQ", e, 32)
            return s * 512, (l - s + 1) * 512
    raise ValueError("partition %s not found" % want)

def raw_rename(f, base, size):
    """Fallback: find the dirent by raw byte scan (header: inode u32, rec_len u16, name_len u8, type u8)."""
    hits, already, pos, tail = 0, 0, 0, len(HASH_NAME) + 8
    DONE_NAME = HASH_NAME[:-1] + b"X"
    CH = 64 << 20
    prev = b""
    while pos < size:
        f.seek(base + pos); buf = f.read(min(CH, size - pos))
        data = prev + buf; off0 = pos - len(prev)
        for needle, is_new in ((HASH_NAME, False), (DONE_NAME, True)):
            i = 0
            while True:
                i = data.find(needle, i)
                if i < 0: break
                if i >= 8 and (off0 + i) >= 0:
                    inum, rl, nl, ft = struct.unpack_from("<IHBB", data, i - 8)
                    if inum and nl == len(needle) and rl >= 8 + nl:
                        if is_new: already += 1
                        else:
                            f.seek(base + off0 + i + len(HASH_NAME) - 1); f.write(b"X"); hits += 1
                i += 1
        prev = data[-tail:] if len(data) > tail else data
        pos += len(buf)
        f.seek(0, 1)
    f.flush()
    return hits, already

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args: sys.exit(__doc__)
    with_product = "--with-product" in sys.argv
    with open(args[0], "r+b") as f:
        base, size = find_partition(f, "vendor_a")
        fs = Ext4(f, base)
        print("vendor_a at 0x%x, %d MB, block size %d" % (base, size >> 20, fs.bs))

        # 1. fstab
        ino_no = fs.lookup("/etc/fstab.gs201"); ino = fs.inode(ino_no)
        new = aether_fstab(with_product)
        if len(new) > ino["size"]: sys.exit("new fstab (%d B) is larger than the original (%d B)" % (len(new), ino["size"]))
        ex = fs.ext_of(ino)
        targets = {pb + b for lb, ln, pb in ex for b in range(ln)}
        users = fs.block_users(targets)
        if users - {ino_no}:
            sys.exit("fstab blocks are shared with other inodes %s; refusing to patch" % sorted(users - {ino_no}))
        data = new + b"\n" * (ino["size"] - len(new))
        pos = 0
        for lb, ln, pb in sorted(ex):
            n = min(ln * fs.bs, ino["size"] - lb * fs.bs)
            if n <= 0: continue
            fs.wr(pb * fs.bs, data[lb * fs.bs:lb * fs.bs + n]); pos += n
        f.flush()
        assert fs.read(fs.inode(ino_no)).startswith(new), "fstab verification failed"
        print("patched /etc/fstab.gs201 (%d B of %d B)" % (len(new), ino["size"]))

        # 2. product sepolicy hash entry
        if with_product:
            print("--with-product: leaving the product sepolicy hash alone")
        else:
            renamed = False
            seen = []
            try:
                sel = fs.inode(fs.lookup("/etc/selinux"))
                for nm, inum, off in fs.dir_entries(sel):
                    if b"sha256" in nm: seen.append(nm.decode(errors="replace"))
                    if nm == HASH_NAME:
                        fs.wr(off + len(nm) - 1, b"X"); renamed = True
                        print("renamed precompiled product sha256 entry (...sha25X)")
                    elif nm == HASH_NAME[:-1] + b"X":
                        renamed = True; print("product sha256 entry already renamed")
            except Exception as e:
                print("directory walk failed: %s" % e)
            if not renamed:
                print("directory walk did not find it (sha256 entries seen: %s); scanning the partition..." % (seen or "none"))
                hits, already = raw_rename(f, base, size)
                print("raw scan: renamed %d, already renamed %d" % (hits, already))
                if hits + already == 0: print("WARNING: could not find the product sha256 entry; send me this output")
        f.flush()
        verify(fs, with_product)

def verify(fs, with_product):
    """Re-read /etc/selinux as one linear byte stream (independent of dir_entries) and report."""
    try:
        ino = fs.inode(fs.lookup("/etc/selinux")); data = fs.read(ino)
        names = []
        for b in range(0, len(data), fs.bs):
            blk = data[b:b + fs.bs]; p = 0
            while p + 8 <= len(blk):
                inum, rl, nl, _ = struct.unpack_from("<IHBB", blk, p)
                if rl < 8: break
                if inum and nl: names.append(blk[p + 8:p + 8 + nl].decode(errors="replace"))
                p += rl
        prod = [n for n in names if "product_sepolicy" in n]
        print("verify: product policy entries now: %s" % (prod or "none visible"))
        if not with_product and any(n.endswith("sha256") for n in prod):
            print("WARNING: the product sha256 entry is still visible to init; send me this output")
    except Exception as e:
        print("verify skipped: %s" % e)

if __name__ == "__main__":
    main()
