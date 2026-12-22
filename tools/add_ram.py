#!/usr/bin/env python3
"""Give the guest more RAM by adding a second memory range ABOVE the pmem disk (disk.bin unchanged).

  python add_ram.py out/aether.dtb [--total-mb 2048]     (needs: pip install fdt; keeps aether.dtb.bak)

Needs a core built with -sMAXIMUM_MEMORY=8gb and the extension that reads the DTB memory ranges.
"""
import os, shutil, sys, fdt

RAM_BASE, LOW = 0x40000000, 0x20000000

def main():
    args = sys.argv[1:]
    if not args: sys.exit(__doc__)
    path = args[0]
    total = int(args[args.index("--total-mb") + 1]) << 20 if "--total-mb" in args else 2 << 30
    d = fdt.parse_dtb(open(path, "rb").read())
    end = RAM_BASE + LOW
    for n in d.root.nodes:
        if n.name.startswith("pmem@"):
            a, b, c, e = n.get_property("reg").data
            end = max(end, (a << 32 | b) + (c << 32 | e))
    high = (end + 0x7FFFFFF) & ~0x7FFFFFF  # 128 MB (sparsemem section) boundary
    size = total - LOW
    if size <= 0: sys.exit("--total-mb must be more than 512")
    d.get_node("memory@40000000").get_property("reg").data[:] = [
        0, RAM_BASE, 0, LOW, high >> 32, high & 0xFFFFFFFF, size >> 32, size & 0xFFFFFFFF]
    if not os.path.exists(path + ".bak"): shutil.copy(path, path + ".bak")
    open(path, "wb").write(d.to_dtb(version=17))
    print("RAM: 512 MB @ %#x + %d MB @ %#x = %d MB (disk ends %#x)" % (RAM_BASE, size >> 20, high, total >> 20, end))

main()
