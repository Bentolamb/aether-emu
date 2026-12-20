#!/usr/bin/env python3
"""Fix SELinux labels for the Aether disk nodes, IN PLACE inside disk.bin (pure Python).

  python patch_selabels.py out/disk.bin [--dry-run]

Pixel's vendor_file_contexts labels /dev/block/platform/14700000\\.ufs/by-name/<part> (misc ->
misc_block_device, userdata -> userdata_block_device, ...). Our disk is /dev/block/platform/
60000000.pmem/..., so every partition gets the generic block_device label and HALs (boot control,
vold checkpoint) are denied -> vold blocks post-fs-data. We rewrite those lines in vendor_a:
  14700000\\.ufs  ->  60000000\\.pmem   (one char longer: we remove one blank from the padding run)
File size/offsets are unchanged. Safe to run twice.
"""
import re, struct, sys

def partitions(f):
    f.seek(512); h = f.read(92)
    if h[:8] != b"EFI PART": sys.exit("no GPT in disk.bin")
    lba = struct.unpack_from("<Q", h, 72)[0]; n, sz = struct.unpack_from("<II", h, 80)
    f.seek(lba * 512); raw = f.read(n * sz); out = {}
    for i in range(n):
        e = raw[i*sz:(i+1)*sz]
        if e[:16] == b"\0" * 16: continue
        a, b = struct.unpack_from("<QQ", e, 32)
        out[e[56:128].decode("utf-16le").rstrip("\0")] = (a * 512, (b - a + 1) * 512)
    return out

OLD = rb"14700000\.ufs"; NEW = rb"60000000\.pmem"
LINE = re.compile(rb"^(/dev/block/platform/)14700000\\\.ufs(\S*)([ \t]+)(.*)$", re.M)

def fix(buf):
    n = skipped = 0
    def sub(m):
        nonlocal n, skipped
        ws = m.group(3)
        if len(ws) < 2:
            skipped += 1; return m.group(0)
        n += 1
        return m.group(1) + NEW + m.group(2) + ws[:-1] + m.group(4)
    return LINE.sub(sub, buf), n, skipped

def dump(f, parts, out="selabels_dump.txt"):
    pat = re.compile(rb"^[^\n]*(by-name|misc_block_device|userdata_block_device|boot_block_device|\.ufs)[^\n]*$", re.M)
    seen = set(); lines = []
    for name in ("vendor_a", "system_ext_a", "system_a"):
        if name not in parts: continue
        off, size = parts[name]; f.seek(off); buf = f.read(size)
        for m in pat.finditer(buf):
            l = m.group(0)
            if len(l) < 300 and l.isascii() and l not in seen and not l.startswith(b"\0"):
                seen.add(l); lines.append(name + ": " + l.decode("ascii", "replace"))
    open(out, "w").write("\n".join(lines[:600]))
    print("wrote", out, len(lines), "lines")

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    if not args: sys.exit(__doc__)
    with open(args[0], "r+b") as f:
        parts = partitions(f)
        if "--dump" in sys.argv: dump(f, parts); return
        total = 0
        for name in ("vendor_a", "system_ext_a", "system_a", "odm_a"):
            if name not in parts: continue
            off, size = parts[name]
            f.seek(off); buf = f.read(size)
            if OLD not in buf: print(f"{name}: no 14700000.ufs labels"); continue
            new, n, skipped = fix(buf)
            if len(new) != len(buf): sys.exit("internal error: length changed")
            left = len(re.findall(rb"14700000\\\.ufs", new))
            print(f"{name}: rewrote {n} label lines, skipped {skipped}, remaining mentions {left}")
            total += n
            if n and not dry:
                f.seek(off); f.write(new)
        print("dry run, nothing written" if dry else f"done ({total} lines)")
main()
