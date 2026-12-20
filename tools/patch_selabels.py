#!/usr/bin/env python3
"""Label the Aether disk NODES (/dev/block/pmem0pN), IN PLACE inside disk.bin (pure Python).

  python patch_selabels.py out/disk.bin [--dry-run]      # patch
  python patch_selabels.py out/disk.bin --dump           # write selabels_dump.txt (read-only)

vendor_file_contexts already labels the by-name SYMLINKS (60000000.pmem/by-name/misc ->
misc_block_device, ...), but init relabels the real nodes by their own path, so /dev/block/pmem0p8
ends up as generic block_device and hal_bootctl / vold are denied (vold then blocks post-fs-data).
We overwrite three unused custom_ab_block_device lines (abl/bl1/bl2) with node rules for
misc, userdata and metadata. Line lengths are preserved (padded with spaces). Safe to run twice.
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


RULE = re.compile(rb"^/dev/block/platform/60000000\.pmem/by-name/(abl|bl1|bl2)_\[ab\][ \t]+u:object_r:custom_ab_block_device:s0[ \t]*$", re.M)
WANT = (("misc", b"misc_block_device"), ("userdata", b"userdata_block_device"), ("metadata", b"metadata_block_device"))

def gpt_index(f):
    f.seek(512); h = f.read(92)
    lba = struct.unpack_from("<Q", h, 72)[0]; n, sz = struct.unpack_from("<II", h, 80)
    f.seek(lba * 512); raw = f.read(n * sz); idx = {}
    for i in range(n):
        e = raw[i*sz:(i+1)*sz]
        if e[:16] == b"\0" * 16: continue
        idx[e[56:128].decode("utf-16le").rstrip("\0")] = i + 1
    return idx

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    if not args: sys.exit(__doc__)
    with open(args[0], "r+b") as f:
        parts = partitions(f)
        if "--dump" in sys.argv: dump(f, parts); return
        idx = gpt_index(f)
        off, size = parts["vendor_a"]
        f.seek(off); buf = bytearray(f.read(size))
        rules = []
        for name, typ in WANT:
            if name not in idx: sys.exit("partition %s not in GPT" % name)
            line = b"/dev/block/pmem0p%d u:object_r:%s:s0" % (idx[name], typ)
            if line in buf: print("already present:", line.decode()); continue
            rules.append(line)
        slots = list(RULE.finditer(bytes(buf)))
        if len(slots) < len(rules): sys.exit("only %d free label lines found, need %d" % (len(slots), len(rules)))
        for line, m in zip(rules, slots):
            old = m.group(0)
            if len(line) > len(old): sys.exit("rule longer than slot")
            print("slot @%#x: %s  ->  %s" % (off + m.start(), old[:60].decode(), line.decode()))
            buf[m.start():m.end()] = line.ljust(len(old))
        if rules and not dry:
            f.seek(off); f.write(bytes(buf))
        print("dry run, nothing written" if dry else "done (%d rules)" % len(rules))
main()
