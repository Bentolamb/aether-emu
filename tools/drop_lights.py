#!/usr/bin/env python3
"""Stop Android from waiting for Pixel HALs that have no hardware here (lights, sensors) (pure Python, works in PowerShell).

  python drop_lights.py C:\\Users\\bento\\out\\disk.bin

The lights HAL waits forever for Pixel display hardware that Aether does not have, so system_server blocks on
android.hardware.light.ILights and the watchdog kills it. Renaming the declaration in the vendor
manifest (same length, edited in place) makes Android carry on without them. The sensors HAL is the same story:
it never registers, and system_server's main thread blocks on the sensor service. Safe to run again.
"""
import struct, sys

# (declaration in the vendor manifest, same-length replacement)
HALS = [(b"<name>android.hardware.light</name>", b"<name>android.hardware.lighX</name>"),
        (b"<name>android.hardware.sensors</name>", b"<name>android.hardware.sensorX</name>")]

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
        longest = max(len(o) for o, _ in HALS)
        pos, tail, hits, done = 0, b"", {}, set()
        while pos < size:
            f.seek(base + pos); chunk = f.read(min(1 << 24, size - pos))
            buf = tail + chunk; start = base + pos - len(tail)
            for old, new in HALS:
                for needle in (old, new):
                    i = buf.find(needle)
                    while i >= 0:
                        if needle == old: hits[start + i] = new
                        else: done.add(new)
                        i = buf.find(needle, i + 1)
            pos += len(chunk); tail = buf[-longest + 1:]
        for at, new in hits.items():
            f.seek(at); f.write(new)
    for old, new in HALS:
        name = old[6:-7].decode()
        count = sum(1 for v in hits.values() if v == new)
        state = "removed %d declaration(s)" % count if count else "already removed" if new in done else "NOT FOUND, send me this output"
        print("%s: %s" % (name, state))

main()
