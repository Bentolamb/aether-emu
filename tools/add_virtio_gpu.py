#!/usr/bin/env python3
"""Tell the guest about the virtual graphics card (virtio-mmio at 0x0a000000, SPI 16).

  python add_virtio_gpu.py out/aether.dtb     (needs: pip install fdt; keeps aether.dtb.nogpu)

Needs a core built with virtio_gpu.h. The guest also needs virtio_mmio.ko and virtio-gpu.ko.
"""
import os, shutil, sys, fdt

NAME = "virtio_mmio@a000000"

def main():
    if len(sys.argv) != 2: sys.exit(__doc__)
    path = sys.argv[1]
    d = fdt.parse_dtb(open(path, "rb").read())
    if any(n.name == NAME for n in d.root.nodes):
        print("already there:", NAME); return
    node = fdt.Node(NAME)
    node.append(fdt.PropStrings("compatible", "virtio,mmio"))
    node.append(fdt.PropWords("reg", 0, 0x0A000000, 0, 0x200))   # root uses 2 address + 2 size cells
    node.append(fdt.PropWords("interrupts", 0, 16, 4))           # SPI 16, level high
    d.root.append(node)
    if not os.path.exists(path + ".nogpu"): shutil.copy(path, path + ".nogpu")
    open(path, "wb").write(d.to_dtb(version=17))
    print("added", NAME, "to", path)

main()
