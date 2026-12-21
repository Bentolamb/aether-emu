#!/usr/bin/env python3
"""Read-only: list APEX files (and sizes) in disk.bin, to estimate first-boot apexd decompression.

  python list_apex.py C:\\Users\\bento\\out\\disk.bin      (keep patch_vendor.py in the same folder)
"""
import os, struct, sys
here = os.path.dirname(os.path.abspath(__file__))
ns = {}
exec(open(os.path.join(here, "patch_vendor.py"), encoding="utf-8").read().split("def main")[0], ns)
Ext4, find_partition = ns["Ext4"], ns["find_partition"]
DIRS = {"system_a": ["/system/apex", "/apex"], "system_ext_a": ["/apex"], "vendor_a": ["/apex"]}
tot = {}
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
                print("  %-60s %8.1f MB" % (name, n["size"] / 1e6))
print("TOTAL", {k: "%d files, %.0f MB" % (v[0], v[1] / 1e6) for k, v in tot.items()})
