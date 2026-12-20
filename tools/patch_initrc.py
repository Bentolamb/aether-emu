#!/usr/bin/env python3
"""Unblock post-fs-data / zygote-start IN PLACE inside disk.bin (pure Python, same-length edits).

  python patch_initrc.py out/disk.bin [--dry-run]

No KeyMint/Trusty exists in the emulator, so keystore2 and odsign never finish. init.rc waits on
props they would set (keystore.module_hash.sent, odsign.key.done, odsign.verification.done).
We turn those waits into setprops and stop starting odsign. Safe to run twice.
"""
import struct, sys

EDITS = [
    (b"wait_for_prop keystore.module_hash.sent true", b"setprop keystore.module_hash.sent true"),
    (b"wait_for_prop odsign.key.done 1", b"setprop odsign.key.done 1"),
    (b"wait_for_prop odsign.verification.done 1", b"setprop odsign.verification.done 1"),
    (b"\n    start odsign\n", b"\n    # odsign\n"),
]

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

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    if not args: sys.exit(__doc__)
    with open(args[0], "r+b") as f:
        off, size = partitions(f)["system_a"]
        f.seek(off); buf = bytearray(f.read(size)); total = 0
        for old, new in EDITS:
            new = new.ljust(len(old))
            if len(new) != len(old): sys.exit("length mismatch: %r" % old)
            pos = 0; n = 0
            while True:
                i = buf.find(old, pos)
                if i < 0: break
                buf[i:i+len(old)] = new; pos = i + len(old); n += 1
            print("%-50s %d hit(s)" % (old.strip().decode(), n)); total += n
        if total and not dry:
            f.seek(off); f.write(bytes(buf))
        print("dry run, nothing written" if dry else "done (%d edits)" % total)
main()
