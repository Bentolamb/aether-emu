#!/usr/bin/env python3
"""Read-only probe of the tangorpro ext4 images. Pure Python, works on Windows (no WSL needed).

Usage:   python probe_ext4.py "C:\\path\\to\\tangorpro-image"
Writes:  probe.txt (next to where you run it). Paste or attach that file.
"""
import os, struct, sys

INCOMPAT = {0x1: "filetype", 0x2: "recover", 0x4: "journal_dev", 0x8: "meta_bg", 0x40: "extents", 0x80: "64bit",
            0x100: "mmp", 0x200: "flex_bg", 0x400: "ea_inode", 0x1000: "dirdata", 0x2000: "csum_seed",
            0x4000: "largedir", 0x8000: "inline_data", 0x10000: "encrypt", 0x20000: "casefold"}
COMPAT = {0x1: "prealloc", 0x2: "imagic", 0x4: "has_journal", 0x8: "ext_attr", 0x10: "resize_inode",
          0x20: "dir_index", 0x40: "lazy_bg", 0x100: "sparse_super2", 0x200: "fast_commit", 0x400: "stable_inodes"}
RO = {0x1: "sparse_super", 0x2: "large_file", 0x8: "huge_file", 0x10: "gdt_csum", 0x20: "dir_nlink",
      0x40: "extra_isize", 0x80: "has_snapshot", 0x100: "quota", 0x200: "bigalloc", 0x400: "metadata_csum",
      0x1000: "readonly", 0x2000: "project", 0x4000: "shared_blocks", 0x8000: "verity"}

def names(v, tbl):
    return " ".join(n for b, n in tbl.items() if v & b) + (" +unknown:0x%x" % (v & ~sum(tbl)) if v & ~sum(tbl) else "")

class Ext4:
    def __init__(self, path):
        self.f = open(path, "rb")
        sb = self.rd(1024, 1024)
        if struct.unpack_from("<H", sb, 0x38)[0] != 0xEF53:
            raise ValueError("not ext4 (magic mismatch)")
        self.sb = sb
        self.inodes = struct.unpack_from("<I", sb, 0)[0]
        self.blocks = struct.unpack_from("<I", sb, 4)[0] | (struct.unpack_from("<I", sb, 0x150)[0] << 32)
        self.free_blocks = struct.unpack_from("<I", sb, 0xC)[0] | (struct.unpack_from("<I", sb, 0x158)[0] << 32)
        self.first_data = struct.unpack_from("<I", sb, 0x14)[0]
        self.bs = 1024 << struct.unpack_from("<I", sb, 0x18)[0]
        self.ipg = struct.unpack_from("<I", sb, 0x28)[0]
        self.isz = struct.unpack_from("<H", sb, 0x58)[0]
        self.compat, self.incompat, self.ro = struct.unpack_from("<III", sb, 0x5C)
        self.label = sb[0x78:0x88].split(b"\0")[0].decode(errors="replace")
        self.dsz = struct.unpack_from("<H", sb, 0xFE)[0] if self.incompat & 0x80 else 32
        if self.dsz < 32: self.dsz = 32

    def rd(self, off, n):
        self.f.seek(off); return self.f.read(n)

    def block(self, n, cnt=1):
        return self.rd(n * self.bs, self.bs * cnt)

    def inode(self, num):
        g, idx = divmod(num - 1, self.ipg)
        gdt = (self.first_data + 1) * self.bs + g * self.dsz
        gd = self.rd(gdt, self.dsz)
        itab = struct.unpack_from("<I", gd, 8)[0]
        if self.dsz >= 64: itab |= struct.unpack_from("<I", gd, 0x28)[0] << 32
        raw = self.rd(itab * self.bs + idx * self.isz, self.isz)
        mode, = struct.unpack_from("<H", raw, 0)
        size = struct.unpack_from("<I", raw, 4)[0] | (struct.unpack_from("<I", raw, 0x6C)[0] << 32)
        flags, = struct.unpack_from("<I", raw, 0x20)
        iblocks, = struct.unpack_from("<I", raw, 0x1C)
        return {"mode": mode, "size": size, "flags": flags, "iblock": raw[0x28:0x28 + 60], "nblocks": iblocks}

    def extents(self, node, out):
        magic, entries, _, depth = struct.unpack_from("<HHHH", node, 0)
        if magic != 0xF30A: raise ValueError("bad extent header")
        for i in range(entries):
            e = node[12 + i * 12:24 + i * 12]
            if depth == 0:
                lb, ln, hi, lo = struct.unpack("<IHHI", e)
                if ln > 32768: ln -= 32768      # uninitialised extent still reads as zeros in practice; fine for probing
                out.append((lb, ln, (hi << 32) | lo))
            else:
                _, lo, hi, _ = struct.unpack("<IIHH", e)
                self.extents(self.block((hi << 32) | lo), out)

    def read(self, ino, limit=None):
        i = ino if isinstance(ino, dict) else self.inode(ino)
        size = i["size"] if limit is None else min(i["size"], limit)
        if i["flags"] & 0x10000000:                 # inline data
            return i["iblock"][:size]
        if not (i["flags"] & 0x80000):
            raise ValueError("block-mapped (non-extent) inode not supported")
        ext = []; self.extents(i["iblock"], ext)
        buf = bytearray(size)
        for lb, ln, pb in ext:
            start = lb * self.bs
            if start >= size: continue
            n = min(ln * self.bs, size - start)
            buf[start:start + n] = self.rd(pb * self.bs, n)
        return bytes(buf)

    def listdir(self, ino):
        data = self.read(ino)
        out = []
        for b in range(0, len(data), self.bs):
            blk = data[b:b + self.bs]; p = 0
            while p + 8 <= len(blk):
                inum, rl, nl, ft = struct.unpack_from("<IHBB", blk, p)
                if rl < 8: break
                if inum and nl:
                    nm = blk[p + 8:p + 8 + nl].decode(errors="replace")
                    if nm not in (".", ".."): out.append((nm, inum, ft))
                p += rl
        return sorted(out)

    def lookup(self, path, follow=True, depth=0):
        cur = 2
        parts = [p for p in path.split("/") if p]
        while parts:
            name = parts.pop(0)
            ent = dict((n, i) for n, i, _ in self.listdir(cur)).get(name)
            if ent is None: raise FileNotFoundError(path)
            ino = self.inode(ent)
            if (ino["mode"] & 0xF000) == 0xA000 and (follow or parts) and depth < 20:
                tgt = (ino["iblock"][:ino["size"]] if ino["size"] < 60 and ino["nblocks"] == 0 else self.read(ino)).decode()
                if tgt.startswith("/"): cur = 2
                parts = [p for p in tgt.split("/") if p] + parts
                depth += 1
                continue
            cur = ent
        return cur

def kind(mode):
    return {0x4000: "d", 0x8000: "-", 0xA000: "l"}.get(mode & 0xF000, "?")

def main():
    d = sys.argv[1] if len(sys.argv) > 1 else "."
    out = []
    P = out.append
    def img(n):
        p = os.path.join(d, n + ".img")
        return Ext4(p) if os.path.isfile(p) else None
    def ls(fs, path):
        try:
            ino = fs.lookup(path)
            for nm, i, _ in fs.listdir(ino):
                x = fs.inode(i)
                P("  %s %12d  %s" % (kind(x["mode"]), x["size"], nm))
        except Exception as e:
            P("  (%s: %s)" % (path, e))
    def cat(fs, path, maxb=6000):
        try:
            data = fs.read(fs.lookup(path), maxb)
            P(data.decode(errors="replace").rstrip("\n"))
        except Exception as e:
            P("  (%s: %s)" % (path, e))
    fss = {}
    for n in ("system", "system_ext", "vendor", "product"):
        try:
            fss[n] = img(n)
        except Exception as e:
            P("=== %s: ERROR %s" % (n, e)); fss[n] = None
            continue
        fs = fss[n]
        if not fs: P("=== %s: image missing" % n); continue
        P("=== %s: superblock" % n)
        P("  label=%r block_size=%d blocks=%d free=%d inode_size=%d" % (fs.label, fs.bs, fs.blocks, fs.free_blocks, fs.isz))
        P("  compat:   " + names(fs.compat, COMPAT))
        P("  incompat: " + names(fs.incompat, INCOMPAT))
        P("  ro_compat:" + " " + names(fs.ro, RO))
    v = fss.get("vendor")
    if v:
        P("\n=== vendor: /etc/fstab.gs201"); cat(v, "/etc/fstab.gs201")
        P("\n=== vendor: ls /etc/init"); ls(v, "/etc/init")
        P("\n=== vendor: ls /etc/init/hw"); ls(v, "/etc/init/hw")
        P("\n=== vendor: mount_all / fstab / f2fs lines in rc files")
        for sub in ("/etc/init", "/etc/init/hw"):
            try:
                for nm, i, _ in v.listdir(v.lookup(sub)):
                    if not nm.endswith(".rc"): continue
                    try:
                        txt = v.read(v.lookup(sub + "/" + nm), 400000).decode(errors="replace")
                    except Exception:
                        continue
                    for ln, line in enumerate(txt.splitlines(), 1):
                        if any(k in line for k in ("mount_all", "fstab", "f2fs", "mount_fstab", "swapon", "metadata")):
                            P("  %s/%s:%d: %s" % (sub, nm, ln, line.strip()[:200]))
            except Exception as e:
                P("  (%s: %s)" % (sub, e))
        P("\n=== vendor: ls /etc/selinux"); ls(v, "/etc/selinux")
        for nm in ("plat", "system_ext", "product"):
            P("  sha256 %s:" % nm)
            cat(v, "/etc/selinux/precompiled_sepolicy.%s_sepolicy_and_mapping.sha256" % nm, 200)
    s = fss.get("system")
    if s:
        P("\n=== system: ls /"); ls(s, "/")
        for pre in ("/system", ""):
            P("\n=== system: ls %s/etc/selinux" % pre); ls(s, pre + "/etc/selinux")
            P("  sha256 plat:"); cat(s, pre + "/etc/selinux/plat_sepolicy_and_mapping.sha256", 200)
    for n in ("system_ext", "product"):
        fs = fss.get(n)
        if fs:
            P("\n=== %s: ls /etc/selinux" % n); ls(fs, "/etc/selinux")
            P("  sha256:"); cat(fs, "/etc/selinux/%s_sepolicy_and_mapping.sha256" % n, 200)
    open("probe.txt", "w", encoding="utf-8").write("\n".join(out) + "\n")
    print("Done. Wrote probe.txt (%d lines). Paste or attach it." % len(out))

if __name__ == "__main__":
    main()
