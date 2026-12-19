from pathlib import Path

ROOT = Path(r"C:\Users\bento\Documents\AEoT")
SRC = ROOT / "merged_initrd.cpio"
NEW_SEPOLICY = ROOT / "sepolicy.new"
OUT = ROOT / "merged_initrd_init.cpio"

assert SRC.exists() and NEW_SEPOLICY.exists(), "Need merged_initrd.cpio and sepolicy.new"
new_blob = NEW_SEPOLICY.read_bytes()
data = SRC.read_bytes()

def align4(n: int) -> int:
    return (n + 3) & ~3

out = bytearray()
off = 0
replaced = False

while off + 110 <= len(data):
    magic = data[off:off+6]
    if magic not in (b"070701", b"070702"):
        break
    hdr = bytearray(data[off:off+110])
    namesize = int(hdr[94:102], 16)
    filesize = int(hdr[54:62], 16)
    name_start = off + 110
    name = data[name_start:name_start+namesize].rstrip(b"\x00").decode("utf-8", "replace").lstrip("./")
    data_start = align4(name_start + namesize)
    payload = data[data_start:data_start+filesize]
    next_off = align4(data_start + filesize)

    if name == "sepolicy":
        payload = new_blob
        hdr[54:62] = f"{len(payload):08x}".encode("ascii")
        replaced = True

    out.extend(hdr)
    out.extend(data[name_start:name_start+namesize])
    while len(out) & 3:
        out.append(0)
    out.extend(payload)
    while len(out) & 3:
        out.append(0)

    if name == "TRAILER!!!":
        break
    off = next_off

assert replaced, "Could not find 'sepolicy' entry in cpio"
OUT.write_bytes(bytes(out))
print(f"[OK] Wrote {OUT.name} ({len(out):,} B) with sepolicy={len(new_blob):,} B")
