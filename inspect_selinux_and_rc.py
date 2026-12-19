import re
from pathlib import Path

ROOT = Path(r"C:\Users\bento\Documents\AEoT")
IMG = Path(r"C:\Users\bento\Downloads\Pixel_Tablet_Image_(tangorpro)\tangorpro\tangorpro-files\aeot_extracted\virt\Image")


def parse_cpio_newc(buf: bytes):
    entries = {}
    pos, n = 0, len(buf)
    while pos + 110 <= n:
        if buf[pos:pos + 6] not in (b"070701", b"070702"):
            break
        mode = int(buf[pos + 14:pos + 22], 16)
        fsize = int(buf[pos + 54:pos + 62], 16)
        rmaj = int(buf[pos + 78:pos + 86], 16)
        rmin = int(buf[pos + 86:pos + 94], 16)
        nsize = int(buf[pos + 94:pos + 102], 16)
        name_start = pos + 110
        name = buf[name_start:name_start + nsize].rstrip(b"\x00").decode("utf-8", "replace")
        data_start = (name_start + nsize + 3) & ~3
        data_end = data_start + fsize
        pos = (data_end + 3) & ~3
        if name == "TRAILER!!!":
            break
        entries[name] = (mode, rmaj, rmin, buf[data_start:data_end])
    return entries


entries = parse_cpio_newc((ROOT / "merged_initrd.cpio").read_bytes())
print(f"=== merged_initrd.cpio: {len(entries)} entries ===")

print("\n=== /dev nodes ===")
for k in sorted(entries):
    if k.startswith("dev/"):
        mode, rmaj, rmin, _ = entries[k]
        print(f"  {mode:06o} rdev=({rmaj},{rmin}) {k}")

print("\n=== prop.default (key build/security/adb props) ===")
if "prop.default" in entries:
    text = entries["prop.default"][3].decode("utf-8", "replace")
    keys = (
        "ro.build.type", "ro.build.tags", "ro.build.version.release",
        "ro.build.fingerprint", "ro.product.device", "ro.debuggable",
        "ro.secure", "ro.adb.secure", "ro.allow.mock", "selinux", "persist.sys.usb",
    )
    for line in text.splitlines():
        if any(line.startswith(k) or k in line.split("=")[0] for k in keys):
            print(" ", line)

for rc in sorted(entries):
    if rc.endswith(".rc"):
        if rc.startswith("init.recovery") or rc == "init.rc":
            print(f"\n=== {rc} ({len(entries[rc][3])} B) ===")
            print(entries[rc][3].decode("utf-8", "replace")[:2000])

print("\n=== all .rc files ===")
for rc in sorted(entries):
    if rc.endswith(".rc"):
        print(f"  {len(entries[rc][3]):>8,} B  {rc}")

print("\n=== sepolicy size ===")
if "sepolicy" in entries:
    print(f"  sepolicy: {len(entries['sepolicy'][3]):,} B")

print("\n=== init SELinux / permissive string checks ===")
for bin_name in ("init", "system/bin/init"):
    if bin_name in entries:
        b = entries[bin_name][3]
        print(f"  [{bin_name}] ({len(b):,} B)")
        for needle in (
            b"androidboot.selinux",
            b"ro.boot.selinux",
            b"permissive",
            b"SELinux is disabled",
            b"Cannot load SELinux policy",
            b"Could not set enforcing",
            b"selinux_android_restorecon",
            b"Failed to restorecon",
            b"IsEnforcing",
            b"enforcing=",
        ):
            cnt = b.count(needle)
            if cnt:
                print(f"    {needle.decode():28s}: {cnt}")

print("\n=== Image SELinux bootparam probes ===")
img = IMG.read_bytes()
for needle in (
    b"SELinux:  Starting in permissive",
    b"SELinux:  Disabled at boot",
    b"SELinux:  Permission",
    b"enforcing=",
    b"selinux=",
    b"CONFIG_SECURITY_SELINUX_DEVELOP",
    b"enforcing_setup",
    b"selinux_enabled_setup",
):
    print(f"  {needle.decode():34s}: {'FOUND' if needle in img else 'missing'}")

# Show brief context around 'Disabled at boot' or 'Starting in permissive'
for pat in (rb"SELinux:\s+Disabled[^\x00]{0,60}", rb"SELinux:\s+Starting[^\x00]{0,60}"):
    m = re.search(pat, img)
    if m:
        print("  MATCH:", m.group(0).decode("ascii", "replace"))
