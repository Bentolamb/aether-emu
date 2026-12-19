import shutil
import struct
from pathlib import Path

ROOT = Path(r"C:\Users\bento\Documents\AEoT")
BASE_DTB = ROOT / "aeot_virt_sh.dtb"
INIT_DTB = ROOT / "aeot_virt_init.dtb"
OUT_DTB = ROOT / "aeot_android_init.dtb"
BAK_DTB = ROOT / "aeot_virt_sh.dtb.bak_shell"

assert BASE_DTB.exists(), f"Missing {BASE_DTB}"
if not BAK_DTB.exists():
    shutil.copy2(BASE_DTB, BAK_DTB)
    print(f"[OK] Backed up {BASE_DTB.name} -> {BAK_DTB.name}")

src_path = INIT_DTB if INIT_DTB.exists() else BASE_DTB
data = bytearray(src_path.read_bytes())
print(f"[*] Source DTB: {src_path.name} ({len(data):,} B)")

# Validate FDT header
assert len(data) >= 40 and struct.unpack(">I", data[:4])[0] == 0xD00DFEED, "Not a valid FDT/DTB blob"

targets = [
    b"rdinit=/system/bin/sh",
    b"rdinit=/bin/sh",
    b"rdinit=/init",
]
replacement = b"rdinit=/init"

patched = False
for old in targets:
    if old == replacement and old in data:
        patched = True
        print("[OK] Already contains rdinit=/init")
        break
    idx = 0
    count = 0
    while True:
        pos = data.find(old, idx)
        if pos == -1:
            break
        end = pos + len(old)
        # Keep NUL-terminated or space-delimited boundary intact
        if end < len(data) and data[end] not in (0, 32):
            idx = end
            continue
        # Replace in-place and pad remaining bytes with spaces (if before space) or NULs (if before NUL)
        pad_byte = data[end] if end < len(data) else 0
        new_slice = replacement
        if len(new_slice) < len(old):
            fill = b" " if pad_byte == 32 else b"\x00"
            new_slice = new_slice + fill * (len(old) - len(new_slice))
        data[pos:end] = new_slice
        count += 1
        idx = pos + len(new_slice)
    if count:
        patched = True
        print(f"[OK] Replaced {count} occurrence(s) of {old!r} -> {replacement!r}")
        break

assert patched, "Could not find rdinit= in the source DTB."

# Recompute FDT total_size only if length changed (it stays identical here)
struct.pack_into(">I", data, 4, len(data))

OUT_DTB.write_bytes(bytes(data))
print(f"[OK] Wrote {OUT_DTB.name} ({OUT_DTB.stat().st_size:,} B)")
