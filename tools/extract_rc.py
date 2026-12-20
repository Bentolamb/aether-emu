#!/usr/bin/env python3
"""Read-only: copy Android init scripts and VINTF manifests out of disk.bin into one zip.

  python extract_rc.py C:\\Users\\bento\\out\\disk.bin     # writes aether_rc.zip next to where you run it

Pure Python (reuses the ext4 reader from patch_vendor.py, so keep both files in the same folder).
Nothing in disk.bin is modified.
"""
import os, struct, sys, zipfile
here = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(here, "patch_vendor.py"), encoding="utf-8").read()
ns = {}
exec(src[:src.index("def main")], ns)
Ext4, find_partition = ns["Ext4"], ns["find_partition"]

WANT = {  # partition -> directories (walked recursively)
    "system_a": ["/system/etc/init", "/system/etc/vintf", "/etc/init", "/etc/vintf"],
    "system_ext_a": ["/etc/init", "/etc/vintf"],
    "vendor_a": ["/etc/init", "/etc/vintf"],
}

def walk(fs, ino_num, prefix, out, depth=0):
    if depth > 6: return
    try: entries = list(fs.dir_entries(fs.inode(ino_num)))
    except (ValueError, struct.error): return
    for nm, inum, _ in entries:
        name = nm.decode(errors="replace")
        if name in (".", ".."): continue
        node = fs.inode(inum); mode = node["mode"] & 0xF000
        p = prefix + "/" + name
        if mode == 0x4000: walk(fs, inum, p, out, depth + 1)
        elif mode == 0x8000 and node["size"] < 4_000_000:
            try: out[p] = fs.read(node)
            except Exception as e: out[p] = ("<read error %s>" % e).encode()

def main():
    if len(sys.argv) < 2: sys.exit(__doc__)
    n = 0
    with open(sys.argv[1], "rb") as f, zipfile.ZipFile("aether_rc.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for part, dirs in WANT.items():
            try: base, _ = find_partition(f, part)
            except ValueError: print("skip", part); continue
            fs = Ext4(f, base)
            for d in dirs:
                try: cur = fs.lookup(d)
                except (FileNotFoundError, ValueError): continue
                files = {}
                try: walk(fs, cur, d, files)
                except (ValueError, FileNotFoundError, struct.error): continue
                for p, data in files.items():
                    if p.startswith("/system/") and part == "system_a": p = p[len("/system"):]
                    name = part.replace("_a", "") + p
                    if name not in z.namelist(): z.writestr(name, data); n += 1
            print(part, "ok")
    print("wrote aether_rc.zip with", n, "files")
main()
