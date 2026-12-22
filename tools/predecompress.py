#!/usr/bin/env python3
"""Decompress the image's compressed APEXes on the PC into a fresh /data inside disk.bin.

  python predecompress.py out/disk.bin        (keep patch_vendor.py in the same folder)

apexd reuses /data/apex/decompressed/<name>@<version>.decompressed.apex if it matches and is labeled
staging_data_file, instead of spending hours decompressing in the emulator.
REFORMATS the userdata partition (blank on a freshly built disk). Pure Python, safe to run twice.
"""
import io, os, struct, sys, uuid, zipfile

BS, BPG, IPG, ISZ = 4096, 32768, 8192, 256
ITB = IPG * ISZ // BS  # inode table blocks per group

def has_super(g):
    if g < 2: return True
    for b in (3, 5, 7):
        n = b
        while n < g: n *= b
        if n == g: return True
    return False

class Mkfs:
    """Just enough ext4: extents, filetype, sparse_super, in-inode SELinux labels, no journal."""
    def __init__(self, f, base, size):
        self.f, self.base, self.blocks = f, base, size // BS
        self.groups = (self.blocks + BPG - 1) // BPG
        self.gdt_blocks = (self.groups * 32 + BS - 1) // BS
        if 0 < self.blocks % BPG < ITB + self.gdt_blocks + 64:   # drop a too-small last group
            self.groups -= 1; self.blocks = self.groups * BPG
        self.used = set(); self.inodes = {}; self.next_ino = 11; self.dirs = {}; self.meta = []
        for g in range(self.groups):
            b = g * BPG
            if has_super(g):
                self.used.update(range(b, b + 1 + self.gdt_blocks)); b += 1 + self.gdt_blocks
            self.meta.append((b, b + 1, b + 2))
            self.used.update(range(b, b + 2 + ITB))
        self.cursor = 0

    def write_block(self, n, data):
        self.f.seek(self.base + n * BS); self.f.write(data)

    def alloc(self, count):
        """Return [(start, length), ...] runs covering `count` free blocks."""
        runs = []
        while count:
            while self.cursor in self.used: self.cursor += 1
            start = self.cursor; n = 0
            while n < count and n < 32768 and start + n < self.blocks and start + n not in self.used: n += 1
            if not n: sys.exit("userdata is full (build the disk with a bigger --userdata-mb)")
            self.used.update(range(start, start + n)); runs.append((start, n)); self.cursor += n; count -= n
        if len(runs) > 4: sys.exit("file too fragmented")
        return runs

    def add(self, parent, name, mode, label, data=None, ino=None):
        if ino is None: ino = self.next_ino; self.next_ino += 1
        is_dir = data is None
        size = BS if is_dir else len(data)
        runs = self.alloc((size + BS - 1) // BS)
        self.inodes[ino] = dict(mode=(0o040000 if is_dir else 0o100000) | mode, size=size,
                                runs=runs, label=label, links=2 if is_dir else 1)
        if is_dir: self.dirs[ino] = [(ino, 2, "."), (parent, 2, "..")]
        else:
            pos = 0
            for start, n in runs:
                chunk = data[pos:pos + n * BS]; pos += n * BS
                self.write_block(start, chunk + b"\0" * (-len(chunk) % BS))
        if ino != parent:
            self.dirs[parent].append((ino, 2 if is_dir else 1, name))
            if is_dir: self.inodes[parent]["links"] += 1
        return ino

    def inode_bytes(self, i):
        b = bytearray(ISZ)
        struct.pack_into("<HHIIIIIHHII", b, 0, i["mode"], 0, i["size"], 0, 0, 0, 0, 0, i["links"],
                         sum(n for _, n in i["runs"]) * 8, 0x80000)
        struct.pack_into("<HHHHI", b, 40, 0xF30A, len(i["runs"]), 4, 0, 0)
        logical = 0
        for k, (start, n) in enumerate(i["runs"]):
            struct.pack_into("<IHHI", b, 52 + 12 * k, logical, n, 0, start); logical += n
        struct.pack_into("<H", b, 128, 32)  # i_extra_isize
        val = i["label"].encode() + b"\0"
        first = 164; off = ISZ - ((len(val) + 3) & ~3)
        struct.pack_into("<I", b, 160, 0xEA020000)
        struct.pack_into("<BBHIII", b, first, 7, 6, off - first, 0, len(val), 0)
        b[first + 16:first + 23] = b"selinux"
        b[off:off + len(val)] = val
        return bytes(b)

    def finish(self):
        for ino, ents in self.dirs.items():
            blk = bytearray(BS); pos = 0
            for k, (child, ftype, name) in enumerate(ents):
                raw = name.encode(); rec = (8 + len(raw) + 3) & ~3
                if k == len(ents) - 1: rec = BS - pos
                if pos + rec > BS: sys.exit("directory too big")
                struct.pack_into("<IHBB", blk, pos, child, rec, len(raw), ftype)
                blk[pos + 8:pos + 8 + len(raw)] = raw; pos += rec
            self.write_block(self.inodes[ino]["runs"][0][0], bytes(blk))
        gdt = bytearray(self.gdt_blocks * BS); free_b = free_i = 0
        for g, (bbm, ibm, itab) in enumerate(self.meta):
            table = bytearray(ITB * BS); bmap = bytearray(BS); imap = bytearray(BS); used_i = ndirs = 0
            for k in range(BPG):
                if g * BPG + k in self.used or g * BPG + k >= self.blocks: bmap[k >> 3] |= 1 << (k & 7)
            for k in range(BS * 8):
                ino = g * IPG + k + 1
                if k >= IPG or ino <= 10 or ino in self.inodes: imap[k >> 3] |= 1 << (k & 7)
                if k < IPG:
                    if ino <= 10 or ino in self.inodes: used_i += 1
                    if ino in self.inodes:
                        table[k * ISZ:(k + 1) * ISZ] = self.inode_bytes(self.inodes[ino])
                        ndirs += ino in self.dirs
            fb = sum(1 for k in range(min(BPG, self.blocks - g * BPG)) if g * BPG + k not in self.used)
            struct.pack_into("<IIIHHH", gdt, g * 32, bbm, ibm, itab, fb, IPG - used_i, ndirs)
            free_b += fb; free_i += IPG - used_i
            self.write_block(bbm, bytes(bmap)); self.write_block(ibm, bytes(imap)); self.write_block(itab, bytes(table))
        fsid = uuid.uuid4().bytes
        for g in range(self.groups):
            if not has_super(g): continue
            sb = bytearray(1024)
            struct.pack_into("<IIIII", sb, 0, self.groups * IPG, self.blocks, 0, free_b, free_i)
            struct.pack_into("<IIIIII", sb, 20, 0, 2, 2, BPG, BPG, IPG)
            struct.pack_into("<HHHHH", sb, 52, 0, 0xFFFF, 0xEF53, 1, 1)
            struct.pack_into("<I", sb, 76, 1)
            struct.pack_into("<IHH", sb, 84, 11, ISZ, g)
            struct.pack_into("<III", sb, 92, 0x8, 0x2 | 0x40, 0x1 | 0x2)
            sb[104:120] = fsid; sb[120:128] = b"userdata"
            struct.pack_into("<HH", sb, 348, 32, 32)
            block = bytearray(BS); at = 1024 if g == 0 else 0
            block[at:at + 1024] = sb
            self.write_block(g * BPG, bytes(block)); self.write_block_run(g * BPG + 1, bytes(gdt))

    def write_block_run(self, n, data):
        self.f.seek(self.base + n * BS); self.f.write(data)

def manifest(pb):
    """(name, version) from apex_manifest.pb"""
    i = 0; name = None; ver = 0
    def varint():
        nonlocal i
        v = s = 0
        while True:
            c = pb[i]; i += 1; v |= (c & 127) << s; s += 7
            if c < 128: return v
    while i < len(pb):
        key = varint(); field, wire = key >> 3, key & 7
        if wire == 0:
            v = varint()
            if field == 2: ver = v
        elif wire == 2:
            n = varint()
            if field == 1: name = pb[i:i + n].decode()
            i += n
        elif wire == 1: i += 8
        elif wire == 5: i += 4
        else: break
    return name, ver

def main():
    if len(sys.argv) < 2: sys.exit(__doc__)
    here = os.path.dirname(os.path.abspath(__file__))
    ns = {}
    exec(open(os.path.join(here, "patch_vendor.py"), encoding="utf-8").read().split("def main")[0], ns)
    Ext4, find_partition = ns["Ext4"], ns["find_partition"]
    with open(sys.argv[1], "r+b") as f:
        base, size = find_partition(f, "userdata")
        found = []
        for part, d in (("system_a", "/system/apex"), ("system_ext_a", "/apex"), ("vendor_a", "/apex")):
            try:
                fs = Ext4(f, find_partition(f, part)[0]); ents = list(fs.dir_entries(fs.inode(fs.lookup(d))))
            except (ValueError, FileNotFoundError, struct.error): continue
            for nm, inum, _ in ents:
                if nm.endswith((b".apex", b".capex")): found.append((fs, inum, nm.decode()))
        fsx = Mkfs(f, base, size)
        L = "u:object_r:%s:s0"
        root = fsx.add(2, "", 0o771, L % "system_data_root_file", ino=2)
        fsx.add(root, "lost+found", 0o700, L % "system_data_file", ino=11); fsx.next_ino = 12
        apex = fsx.add(root, "apex", 0o755, L % "apex_data_file")
        dec = fsx.add(apex, "decompressed", 0o755, L % "staging_data_file")
        n = total = 0
        for fs, inum, fname in sorted(found, key=lambda x: x[2]):
            try:
                with zipfile.ZipFile(io.BytesIO(fs.read(fs.inode(inum)))) as z:
                    if "original_apex" not in z.namelist(): continue
                    name, ver = manifest(z.read("apex_manifest.pb"))
                    data = z.read("original_apex")
            except zipfile.BadZipFile: continue
            out = "%s@%d.decompressed.apex" % (name, ver)
            fsx.add(dec, out, 0o644, L % "staging_data_file", data)
            n += 1; total += len(data); print("  %-70s %6.1f MB" % (out, len(data) / 1e6))
        fsx.finish()
    print("done: %d APEXes, %.0f MB written into userdata" % (n, total / 1e6))

if __name__ == "__main__": main()
