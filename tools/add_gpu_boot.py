#!/usr/bin/env python3
"""Make Android boot with the virtual graphics card: adds the drivers to initrd.cpio and the card to the DTB.

  python add_gpu_boot.py out/initrd.cpio out/aether.dtb DRIVER_FOLDER     (needs: pip install fdt)

Android's first-stage init loads /lib/modules/modules.load by itself. Originals are kept as *.nogpu,
and running this again starts from those, so it is safe to repeat.
"""
import os, shutil, struct, sys, fdt

MODS = ["virtio_mmio.ko", "virtio_dma_buf.ko", "virtio-gpu.ko", "virtio_input.ko"]  # load order
NAME = "virtio_mmio@a000000"

def entry(ino, name, mode, data=b""):
    n = name.encode() + b"\0"
    h = b"070701" + b"".join(b"%08X" % v for v in (ino, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(n), 0))
    out = h + n
    out += b"\0" * (-len(out) % 4) + data
    return out + b"\0" * (-len(out) % 4)

def segment(folder):
    d = "/lib/modules/"
    files = [("modules.load", "".join(m + "\n" for m in MODS).encode()),
             ("modules.dep", "".join(d + m + ":" + (" " + d + "virtio_dma_buf.ko" if m == "virtio-gpu.ko" else "") + "\n"
                                     for m in MODS).encode())]
    files += [(m, open(os.path.join(folder, m), "rb").read()) for m in MODS]
    out = entry(1, "lib", 0o40755) + entry(2, "lib/modules", 0o40755)
    for i, (name, data) in enumerate(files):
        out += entry(3 + i, "lib/modules/" + name, 0o100644, data)
    return out + entry(0, "TRAILER!!!", 0)

def original(path):
    if not os.path.exists(path + ".nogpu"): shutil.copy(path, path + ".nogpu")
    return open(path + ".nogpu", "rb").read()

def split_bootconfig(data):
    """The ramdisk may end in [bootconfig][size u32][checksum u32]"#BOOTCONFIG\\n"; it must stay last."""
    magic = data.rfind(b"#BOOTCONFIG\n")
    if magic < 0 or len(data) - magic > 16: return data, b""
    size = struct.unpack_from("<I", data, magic - 8)[0]
    cut = magic - 8 - size
    return data[:cut], data[cut:magic + 12]

def main():
    if len(sys.argv) != 4: sys.exit(__doc__)
    initrd, dtb, folder = sys.argv[1:]
    missing = [m for m in MODS if not os.path.isfile(os.path.join(folder, m))]
    if missing: sys.exit("missing in %s: %s" % (folder, ", ".join(missing)))
    extra = segment(folder)
    base, bootconfig = split_bootconfig(original(initrd))
    base += b"\0" * (-len(base) % 4)
    original(dtb)
    d = fdt.parse_dtb(open(dtb, "rb").read())          # current DTB, so later RAM changes survive
    chosen = d.get_node("chosen")
    start = 0
    for word in chosen.get_property("linux,initrd-start").data: start = start << 32 | word
    end = start + len(base) + len(extra) + len(bootconfig)
    chosen.get_property("linux,initrd-end").data[:] = [end >> 32, end & 0xFFFFFFFF]
    if not any(n.name == NAME for n in d.root.nodes):
        node = fdt.Node(NAME)
        node.append(fdt.PropStrings("compatible", "virtio,mmio"))
        node.append(fdt.PropWords("reg", 0, 0x0A000000, 0, 0x200))  # root uses 2 address + 2 size cells
        node.append(fdt.PropWords("interrupts", 0, 16, 4))          # SPI 16, level high
        d.root.append(node)
    open(initrd, "wb").write(base + extra + bootconfig)
    open(dtb, "wb").write(d.to_dtb(version=17))
    print("added drivers to %s (+%d KB) and %s to %s" % (initrd, len(extra) >> 10, NAME, dtb))

main()
