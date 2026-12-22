#!/usr/bin/env python3
"""Read-only: list APEX files (and sizes) in disk.bin, to estimate first-boot apexd decompression.

  python list_apex.py C:\\Users\\bento\\out\\disk.bin      (keep patch_vendor.py in the same folder)
"""
import io, os, struct, sys, zipfile
here = os.path.dirname(os.path.abspath(__file__))
ns = {}
exec(open(os.path.join(here, "patch_vendor.py"), encoding="utf-8").read().split("def main")[0], ns)
Ext4, find_partition = ns["Ext4"], ns["find_partition"]
DIRS = {"system_a": ["/system/apex", "/apex"], "system_ext_a": ["/apex"], "vendor_a": ["/apex"]}
tot = {}; comp = [0, 0, 0]

def original_size(data):
    """Uncompressed size of original_apex if this is a compressed APEX (whatever its extension)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z: return z.getinfo("original_apex").file_size
    except (zipfile.BadZipFile, KeyError): return None

with open(sys.argv[1], "rb") as f:
    for part, dirs in DIRS.items():
        try: base, _ = find_partition(f, part)
        except ValueError: continue
        fs = Ext4(f, base)
        for d in dirs:
            try: cur = fs.lookup(d)
            except (FileNotFoundError, ValueError): continue
            try: ents = list(fs.dir_entries(fs.inode(cur)))
            except (ValueError, struct.error): continue
            print("%s:%s" % (part, d))
            for nm, inum, _ in sorted(ents):
                name = nm.decode(errors="replace")
                if name in (".", ".."): continue
                n = fs.inode(inum)
                if n["mode"] & 0xF000 != 0x8000: continue
                ext = name.rsplit(".", 1)[-1]; tot.setdefault(ext, [0, 0])
                tot[ext][0] += 1; tot[ext][1] += n["size"]
                o = original_size(fs.read(n))
                extra = ""
                if o is not None:
                    comp[0] += 1; comp[1] += n["size"]; comp[2] += o
                    extra = "  COMPRESSED -> %.1f MB" % (o / 1e6)
                print("  %-60s %8.1f MB%s" % (name, n["size"] / 1e6, extra))
print("TOTAL", {k: "%d files, %.0f MB" % (v[0], v[1] / 1e6) for k, v in tot.items()})
print("COMPRESSED: %d files, %.0f MB -> %.0f MB after decompression" % (comp[0], comp[1] / 1e6, comp[2] / 1e6))
with open(sys.argv[1], "rb") as f:
    try:
        base, size = find_partition(f, "userdata"); f.seek(base + 1024); sb = f.read(64)
        blocks, free = struct.unpack_from("<I", sb, 4)[0], struct.unpack_from("<I", sb, 12)[0]
        bs = 1024 << struct.unpack_from("<I", sb, 24)[0]
        print("userdata: %.0f MB partition, ext4 %.0f MB, %.0f MB free" % (size / 1e6, blocks * bs / 1e6, free * bs / 1e6))
    except ValueError: print("no userdata partition")
