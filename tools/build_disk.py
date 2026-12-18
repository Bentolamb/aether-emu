#!/usr/bin/env python3
"""Build the Aether Android disk: GPT disk image + patched initrd + DTB.

Run in WSL/Linux (needs mkfs.ext4 and `pip install fdt`).

  python3 build_disk.py --images <tangorpro-image dir> --initrd merged_initrd.cpio \
      --dtb aeot_virt_sh.dtb --out out [--with-product] [--userdata-mb 512]

Writes out/disk.bin, out/initrd.cpio, out/aether.dtb and prints the load addresses
and the RAM_SIZE the core needs. Images are raw ext4, so they are copied as-is.
"""
import argparse, os, struct, subprocess, sys, uuid, zlib

SS = 512
PMEM_DEV = "60000000.pmem"          # DT node pmem@60000000 -> platform device name
RAM_BASE = 0x40000000
GUEST_RAM = 0x20000000              # 512 MB of normal RAM, then the disk
DISK_BASE = RAM_BASE + GUEST_RAM    # 0x60000000
ALIGN = 2048                        # sectors (1 MiB)

def build_partlist(a):
    names = [("system_a", "system.img"), ("system_ext_a", "system_ext.img"),
             ("vendor_a", "vendor.img"), ("vendor_dlkm_a", "vendor_dlkm.img"),
             ("system_dlkm_a", "system_dlkm.img")]
    if a.with_product:
        names.insert(2, ("product_a", "product.img"))
    parts = []
    for n, f in names:
        p = os.path.join(a.images, f)
        if not os.path.isfile(p):
            sys.exit(f"missing {p}")
        parts.append((n, p, os.path.getsize(p)))
    os.makedirs(a.out, exist_ok=True)
    for n, mb in (("metadata", 16), ("userdata", a.userdata_mb), ("misc", 1)):
        p = os.path.join(a.out, f"blank_{n}.img")
        if n == "misc":
            open(p, "wb").write(b"\0" * (mb << 20))
        else:
            if os.path.exists(p): os.remove(p)
            subprocess.run(["mkfs.ext4", "-q", "-F", "-L", n, p, f"{mb}M"], check=True)
        parts.append((n, p, os.path.getsize(p)))
    return parts

def write_disk(parts, path):
    cur = ALIGN
    ents = []
    for n, p, sz in parts:
        sec = ((sz + SS - 1) // SS + ALIGN - 1) // ALIGN * ALIGN
        ents.append((n, p, sz, cur, cur + sec - 1)); cur += sec
    total = (cur + ALIGN + 33 + 4095) // 4096 * 4096   # pmem region must be a multiple of 2 MiB
    last_usable = total - 34
    raw = b""
    for n, p, sz, s, e in ents:
        raw += (uuid.UUID("0FC63DAF-8483-4772-8E79-3D69D8477DE4").bytes_le + uuid.uuid4().bytes_le
                + struct.pack("<QQQ", s, e, 0) + n.encode("utf-16le").ljust(72, b"\0"))
    raw = raw.ljust(128 * 128, b"\0")
    ecrc = zlib.crc32(raw) & 0xffffffff
    guid = uuid.uuid4().bytes_le
    def hdr(cur_lba, bkp, ent_lba):
        h = bytearray(92)
        h[0:8] = b"EFI PART"; struct.pack_into("<IIII", h, 8, 0x10000, 92, 0, 0)
        struct.pack_into("<QQQQ", h, 24, cur_lba, bkp, ALIGN, last_usable)
        h[56:72] = guid
        struct.pack_into("<QIII", h, 72, ent_lba, 128, 128, ecrc)
        struct.pack_into("<I", h, 16, zlib.crc32(bytes(h)) & 0xffffffff)
        return bytes(h).ljust(SS, b"\0")
    with open(path, "wb") as f:
        f.truncate(total * SS)
        mbr = bytearray(512); mbr[450] = 0xEE
        struct.pack_into("<II", mbr, 454, 1, min(total - 1, 0xffffffff)); mbr[510:512] = b"\x55\xaa"
        f.write(mbr); f.write(hdr(1, total - 1, 2)); f.write(raw)
        for n, p, sz, s, e in ents:
            f.seek(s * SS)
            with open(p, "rb") as src:
                while True:
                    b = src.read(1 << 22)
                    if not b: break
                    f.write(b)
        f.seek((total - 33) * SS); f.write(raw)
        f.seek((total - 1) * SS); f.write(hdr(total - 1, 1, total - 33))
    return total * SS, [(n, s * SS, sz) for n, p, sz, s, e in ents]

def fstab(with_product):
    d = f"/dev/block/platform/{PMEM_DEV}/by-name"
    L = ["# Aether: raw ext4 partitions on a RAM-backed GPT disk (no avb, no dynamic partitions)"]
    ro = "noatime,ro"
    for n, mp in (("system", "/system"), ("system_dlkm", "/system_dlkm"), ("system_ext", "/system_ext"),
                  ("product", "/product"), ("vendor", "/vendor"), ("vendor_dlkm", "/vendor_dlkm")):
        if n == "product" and not with_product: continue
        L.append(f"{d}/{n}_a {mp} ext4 {ro} wait,first_stage_mount")
    L.append(f"{d}/misc /misc emmc defaults wait")
    L.append(f"{d}/metadata /metadata ext4 noatime,nosuid,nodev wait,first_stage_mount")
    L.append(f"{d}/userdata /data ext4 noatime,nosuid,nodev latemount,wait")
    return ("\n".join(L) + "\n").encode()

def patch_cpio(src, dst, target_suffix, body):
    data = open(src, "rb").read(); out = bytearray(); j = 0; hit = 0
    while data[j:j + 6] == b"070701":
        f = [int(data[j + 6 + k * 8:j + 14 + k * 8], 16) for k in range(13)]
        fsz, nsz = f[6], f[11]
        name = data[j + 110:j + 110 + nsz - 1].decode()
        off = (j + 110 + nsz + 3) & ~3
        end = (off + fsz + 3) & ~3
        if name.endswith(target_suffix):
            hdr = bytearray(data[j:j + 110]); hdr[6 + 6 * 8:6 + 7 * 8] = b"%08X" % len(body)
            out += hdr + data[j + 110:off] + body + b"\0" * (-len(body) % 4); hit += 1
        else:
            out += data[j:end]
        j = end
        if name == "TRAILER!!!": break
    out += data[j:]
    if not hit: sys.exit("fstab not found in initrd")
    open(dst, "wb").write(out)

def make_dtb(base, out, bootargs, disk_size):
    import fdt
    d = fdt.parse_dtb(open(base, "rb").read())
    d.get_node("memory@40000000").get_property("reg").data[:] = [0, RAM_BASE, 0, GUEST_RAM]
    ch = d.get_node("chosen"); ch.remove_property("bootargs"); ch.append(fdt.PropStrings("bootargs", bootargs))
    n = fdt.Node(f"pmem@{DISK_BASE:x}")
    n.append(fdt.PropStrings("compatible", "pmem-region"))
    n.append(fdt.PropWords("reg", 0, DISK_BASE, disk_size >> 32, disk_size & 0xffffffff))
    d.add_item(n)
    open(out, "wb").write(d.to_dtb(version=17))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", required=True); ap.add_argument("--initrd", required=True)
    ap.add_argument("--dtb", required=True); ap.add_argument("--out", default="out")
    ap.add_argument("--with-product", action="store_true"); ap.add_argument("--userdata-mb", type=int, default=512)
    a = ap.parse_args()
    parts = build_partlist(a)
    size, layout = write_disk(parts, os.path.join(a.out, "disk.bin"))
    size_al = (size + 0xfffff) & ~0xfffff
    patch_cpio(a.initrd, os.path.join(a.out, "initrd.cpio"), "system/etc/fstab.gs201", fstab(a.with_product))
    args = ("earlycon=pl011,0x09000000 console=ttyAMA0,115200 loglevel=8 ignore_loglevel rdinit=/init "
            "androidboot.hardware=gs201 androidboot.fstab_suffix=gs201 androidboot.slot_suffix=_a "
            f"androidboot.boot_devices={PMEM_DEV} androidboot.force_normal_boot=1 "
            "androidboot.selinux=permissive androidboot.verifiedbootstate=orange")
    make_dtb(a.dtb, os.path.join(a.out, "aether.dtb"), args, size)
    print("partitions (offset, size):")
    for n, o, s in layout: print(f"  {n:14s} 0x{o:010x} {s:>14,}")
    print(f"\ndisk.bin {size:,} B -> load at 0x{DISK_BASE:x}, ends 0x{DISK_BASE + size:x}")
    print(f"core RAM_SIZE must be >= 0x{GUEST_RAM + size_al:x} ({(GUEST_RAM + size_al) / 2**30:.2f} GiB)")
    print("load: Image@0x40000000, aether.dtb@0x48000000, initrd.cpio@0x49000000, disk.bin@0x%x" % DISK_BASE)
    print("bootargs:", args)

if __name__ == "__main__":
    main()
