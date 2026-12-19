import struct
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC_CPIO = ROOT / "merged_initrd.cpio"
OUT_CPIO = ROOT / "merged_initrd_init.cpio"

PERMISSIVE_TYPES = {
    "adbd", "charger", "init", "kernel", "recovery",
    "servicemanager", "shell", "su", "ueventd",
}

def extract_sepolicy(data: bytes) -> bytes:
    off = 0
    while off + 110 <= len(data):
        if data[off:off+6] not in (b"070701", b"070702"):
            break
        fs = int(data[off+54:off+62], 16)
        ns = int(data[off+94:off+102], 16)
        name = data[off+110:off+110+ns].rstrip(b"\x00").decode("utf-8", "replace").lstrip("./")
        ds = (off + 110 + ns + 3) & ~3
        if name == "sepolicy":
            return data[ds:ds+fs]
        if name == "TRAILER!!!":
            break
        off = (ds + fs + 3) & ~3
    raise RuntimeError("sepolicy not found")

def encode_ebitmap(bits: list[int]) -> bytes:
    if not bits:
        return struct.pack("<3I", 64, 0, 0)
    nodes = defaultdict(int)
    for b in bits:
        sb = (b // 64) * 64
        nodes[sb] |= 1 << (b - sb)
    sorted_sbs = sorted(nodes.keys())
    highbit = sorted_sbs[-1] + 64
    out = bytearray(struct.pack("<3I", 64, highbit, len(sorted_sbs)))
    for sb in sorted_sbs:
        out.extend(struct.pack("<IQ", sb, nodes[sb]))
    return bytes(out)

def patch_sepolicy(sep: bytes) -> tuple[bytes, int, dict[str, int]]:
    pos = 0
    def u32(n=1):
        nonlocal pos
        vals = struct.unpack_from(f"<{n}I", sep, pos)
        pos += 4 * n
        return vals[0] if n == 1 else vals
    def rbytes(n):
        nonlocal pos
        b = sep[pos:pos+n]
        pos += n
        return b
    def skip_ebitmap():
        nonlocal pos
        _, _, count = u32(3)
        pos += count * 12
    def read_perm_common():
        keylen, _ = u32(2)
        rbytes(keylen)
    def read_common():
        keylen, _, _, nel = u32(4)
        rbytes(keylen)
        for _ in range(nel):
            read_perm_common()
    def read_constraint_expr():
        nexpr = u32()
        for _ in range(nexpr):
            expr_type, _, _ = u32(3)
            if expr_type == 5:
                skip_ebitmap()
                skip_ebitmap()
                skip_ebitmap()
                u32()
    def read_class():
        keylen, comlen, _, _, nel, ncons = u32(6)
        rbytes(keylen)
        if comlen:
            rbytes(comlen)
        for _ in range(nel):
            read_perm_common()
        for _ in range(ncons):
            u32()
            read_constraint_expr()
        nval = u32()
        for _ in range(nval):
            u32()
            read_constraint_expr()
        u32(4)
    def read_role():
        keylen, _, _ = u32(3)
        rbytes(keylen)
        skip_ebitmap()
        skip_ebitmap()
    type_vals = {}
    def read_type():
        keylen, val, _, _ = u32(4)
        nm = rbytes(keylen).decode("utf-8", "replace")
        if nm in PERMISSIVE_TYPES:
            type_vals[nm] = val
    def read_mls_level():
        u32()
        skip_ebitmap()
    def read_mls_range():
        n = u32()
        read_mls_level()
        if n > 1:
            read_mls_level()
    def read_user():
        keylen, _, _ = u32(3)
        rbytes(keylen)
        skip_ebitmap()
        read_mls_range()
        read_mls_level()
    def read_bool():
        _, _, keylen = u32(3)
        rbytes(keylen)
    def read_sens():
        keylen, _ = u32(2)
        rbytes(keylen)
        read_mls_level()
    def read_cat():
        keylen, _, _ = u32(3)
        rbytes(keylen)

    magic, slen = u32(2)
    assert magic == 0xF97CFF8C
    rbytes(slen)
    ver, config, sym_num, ocon_num = u32(4)
    skip_ebitmap()  # policycaps
    perm_start = pos
    skip_ebitmap()  # permissive_map
    perm_end = pos

    readers = [read_common, read_class, read_role, read_type, read_user, read_bool, read_sens, read_cat]
    for i in range(sym_num):
        _, nel = u32(2)
        for _ in range(nel):
            readers[i]()

    avtab_nel_pos = pos
    nel = u32()
    kept = bytearray()
    removed = 0
    for _ in range(nel):
        entry_start = pos
        st, tt, tc, spec = struct.unpack_from("<4H", sep, pos)
        pos += 8
        if spec & 0x0700:
            xspec = sep[pos]
            pos += 34
            if xspec == 0x03:  # AVTAB_XPERMS_NLMSG (unsupported by Linux 6.1.157)
                removed += 1
                continue
        else:
            pos += 4
        kept.extend(sep[entry_start:pos])

    avtab_end = pos
    new_perm_blob = encode_ebitmap(list(type_vals.values()))

    out = bytearray()
    out.extend(sep[:perm_start])
    out.extend(new_perm_blob)
    out.extend(sep[perm_end:avtab_nel_pos])
    out.extend(struct.pack("<I", nel - removed))
    out.extend(kept)
    out.extend(sep[avtab_end:])
    return bytes(out), removed, type_vals

def replace_sepolicy_in_cpio(cpio_bytes: bytes, new_sep: bytes) -> bytes:
    def align4(n): return (n + 3) & ~3
    out = bytearray()
    off = 0
    replaced = False
    while off + 110 <= len(cpio_bytes):
        if cpio_bytes[off:off+6] not in (b"070701", b"070702"):
            break
        hdr = bytearray(cpio_bytes[off:off+110])
        ns = int(hdr[94:102], 16)
        fs = int(hdr[54:62], 16)
        name_start = off + 110
        name = cpio_bytes[name_start:name_start+ns].rstrip(b"\x00").decode("utf-8", "replace").lstrip("./")
        data_start = align4(name_start + ns)
        payload = cpio_bytes[data_start:data_start+fs]
        next_off = align4(data_start + fs)
        if name == "sepolicy":
            payload = new_sep
            hdr[54:62] = f"{len(payload):08x}".encode("ascii")
            replaced = True
        out.extend(hdr)
        out.extend(cpio_bytes[name_start:name_start+ns])
        while len(out) & 3:
            out.append(0)
        out.extend(payload)
        while len(out) & 3:
            out.append(0)
        if name == "TRAILER!!!":
            break
        off = next_off
    assert replaced, "sepolicy not found"
    return bytes(out)

if __name__ == "__main__":
    data = SRC_CPIO.read_bytes()
    old_sep = extract_sepolicy(data)
    new_sep, removed, type_vals = patch_sepolicy(old_sep)
    print(f"[*] Stripped {removed} AVTAB_XPERMS_NLMSG (xspec=0x03) entries")
    print(f"[*] Added permissive_map entries: {sorted(type_vals.items())}")
    print(f"[*] sepolicy size: {len(old_sep):,} B -> {len(new_sep):,} B")
    new_cpio = replace_sepolicy_in_cpio(data, new_sep)
    OUT_CPIO.write_bytes(new_cpio)
    print(f"[OK] Wrote {OUT_CPIO.name} ({len(new_cpio):,} B)")
