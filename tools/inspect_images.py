#!/usr/bin/env python3
"""Report the format of every tangorpro factory image (read-only, reads headers only).

Usage:  python inspect_images.py "C:\\path\\to\\tangorpro-files"  > report.txt
Then paste / attach report.txt.
"""
import gzip, io, os, struct, sys

def rd(f, off, n):
    f.seek(off)
    return f.read(n)

def fs_kind(f):
    h = rd(f, 0, 4)
    if struct.unpack("<I", h)[0] == 0xED26FF3A:
        major, minor, fhsz, chsz, blksz, tblks, tchunks = struct.unpack("<HHHHIII", rd(f, 4, 24))
        return f"ANDROID SPARSE (blk={blksz}, expands to {tblks * blksz:,} B, {tchunks} chunks) -> needs simg2img"
    sb = rd(f, 0x400, 0x60)
    if struct.unpack("<I", sb[:4])[0] == 0xE0F5E1E2:
        comp = struct.unpack("<I", sb[0x14:0x18])[0] if len(sb) >= 0x18 else 0
        return f"EROFS (blk bits={sb[0x0c]}, feature_incompat=0x{struct.unpack('<I', sb[0x10:0x14])[0]:x})"
    if struct.unpack("<I", sb[:4])[0] == 0xF2F52010:
        return "F2FS"
    if struct.unpack("<H", rd(f, 0x438, 2))[0] == 0xEF53:
        blocks = struct.unpack("<I", rd(f, 0x404, 4))[0]
        return f"EXT4 ({blocks} 1K-or-larger blocks in sb)"
    if rd(f, 0x1000, 4) == b"gDla":
        return "LP metadata (super_empty / dynamic partitions)"
    if rd(f, 0, 8) == b"ANDROID!":
        return "ANDROID BOOT IMAGE"
    if rd(f, 0, 8) == b"VNDRBOOT":
        return "VENDOR BOOT IMAGE"
    if rd(f, 0, 4) == b"AVB0":
        return "AVB vbmeta"
    return "unknown, first bytes " + rd(f, 0, 16).hex()

def boot_info(f):
    h = rd(f, 0, 4096)
    magic = h[:8]
    if magic == b"ANDROID!":
        ver = struct.unpack("<I", h[40:44])[0]
        out = [f"  header_version={ver} kernel={struct.unpack('<I', h[8:12])[0]:,} ramdisk={struct.unpack('<I', h[16:20])[0]:,}"]
        out.append("  cmdline=" + h[44:44 + 512].split(b"\0")[0].decode(errors="replace") + h[608:608 + 1024].split(b"\0")[0].decode(errors="replace"))
        return out
    if magic == b"VNDRBOOT":
        ver, page, kaddr, raddr, vr_size = struct.unpack("<IIIII", h[8:28])
        out = [f"  header_version={ver} vendor_ramdisk={vr_size:,} page={page}"]
        out.append("  cmdline=" + h[28:28 + 2048].split(b"\0")[0].decode(errors="replace"))
        return out
    return []

def ramdisk_listing(path):
    """Best effort: find a gzip stream in the image and list its cpio names."""
    data = open(path, "rb").read()
    names = []
    pos = 0
    while True:
        i = data.find(b"\x1f\x8b\x08", pos)
        if i < 0:
            break
        try:
            raw = gzip.GzipFile(fileobj=io.BytesIO(data[i:])).read()
        except Exception:
            pos = i + 3
            continue
        j = 0
        while raw[j:j + 6] == b"070701":
            f = [int(raw[j + 6 + k * 8:j + 14 + k * 8], 16) for k in range(13)]
            fsz, nsz = f[6], f[11]
            name = raw[j + 110:j + 110 + nsz - 1].decode(errors="replace")
            off = (j + 110 + nsz + 3) & ~3
            if name == "TRAILER!!!":
                break
            names.append((name, fsz, raw[off:off + fsz] if fsz < 20000 else b""))
            j = (off + fsz + 3) & ~3
        pos = i + 3
        if names:
            break
    return names

def main():
    d = sys.argv[1] if len(sys.argv) > 1 else "."
    for n in sorted(os.listdir(d)):
        p = os.path.join(d, n)
        if not n.endswith(".img") or not os.path.isfile(p):
            continue
        with open(p, "rb") as f:
            print(f"{n:24s} {os.path.getsize(p):>14,}  {fs_kind(f)}")
            for line in boot_info(f):
                print(line)
    print("\n--- ramdisk contents (gzip only; lz4 ramdisks show nothing) ---")
    for n in ("init_boot.img", "vendor_boot.img", "vendor_kernel_boot.img"):
        p = os.path.join(d, n)
        if os.path.exists(p):
            names = ramdisk_listing(p)
            print(f"{n}: {len(names)} entries" + ("" if names else "  (none readable: probably lz4)"))
            for name, sz, body in names:
                if "fstab" in name or name in ("init", "first_stage_ramdisk") or name.endswith(".rc") and "first_stage" in name:
                    print(f"  {name} ({sz} B)")
                    if body and "fstab" in name:
                        print("    " + body.decode(errors="replace").replace("\n", "\n    "))

if __name__ == "__main__":
    main()
