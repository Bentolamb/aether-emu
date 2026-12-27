#!/usr/bin/env python3
"""Stop Android from waiting for the Pixel lights HAL (pure Python, works in PowerShell).

  python drop_lights.py C:\\Users\\bento\\out\\disk.bin

The HAL waits forever for Pixel display hardware that Aether does not have, so system_server blocks on
android.hardware.light.ILights and the watchdog kills it. Renaming the declaration in the vendor
manifest (same length, edited in place) makes Android carry on without lights. Safe to run again.
"""
import struct, sys

OLD = b"<name>android.hardware.light</name>"
NEW = b"<name>android.hardware.lighX</name>"

def vendor(f):
    f.seek(512); h = f.read(92)
    if h[:8] != b"EFI PART": sys.exit("no GPT in this file; is it disk.bin?")
    lba, n, sz = struct.unpack_from("<QII", h, 72)
    f.seek(lba * 512); ents = f.read(n * sz)
    for i in range(n):
        e = ents[i * sz:(i + 1) * sz]
        if e[56:128].decode("utf-16le").rstrip("\0") == "vendor_a":
            first, last = struct.unpack_from("<QQ", e, 32)
            return first * 512, (last - first + 1) * 512
    sys.exit("vendor_a not found")

def main():
    if len(sys.argv) != 2: sys.exit(__doc__)
    with open(sys.argv[1], "r+b") as f:
        base, size = vendor(f)
        pos, tail, hits, done = 0, b"", set(), set()
        while pos < size:
            f.seek(base + pos); chunk = f.read(min(1 << 24, size - pos))
            buf = tail + chunk; start = base + pos - len(tail)
            for needle, found in ((OLD, hits), (NEW, done)):
                i = buf.find(needle)
                while i >= 0:
                    found.add(start + i); i = buf.find(needle, i + 1)
            pos += len(chunk); tail = buf[-len(OLD) + 1:]
        for at in hits:
            f.seek(at); f.write(NEW)
    if hits: print("done: removed %d lights declaration(s)" % len(hits))
    elif done: print("already done; nothing to change")
    else: print("no lights declaration found; nothing changed. Send me this output")

main()
