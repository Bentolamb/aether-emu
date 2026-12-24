#!/usr/bin/env python3
"""Swap the Pixel's Mali graphics for software graphics in disk.bin, and re-enable SurfaceFlinger and bootanim.

Run inside WSL (Ubuntu), with patch_vendor.py and gfx.zip.001 / .002 next to this script:
  python3 install_gfx.py /mnt/c/Users/bento/out/disk.bin

The original vendor partition is saved as disk.bin.vendor.orig; running again starts from it.
"""
import glob, io, os, re, shutil, struct, subprocess, sys, tempfile, zipfile

here = os.path.dirname(os.path.abspath(__file__))
pv = {"__name__": "pv"}
exec(open(os.path.join(here, "patch_vendor.py"), encoding="utf-8").read().split("\ndef main(")[0], pv)

C = "apex/com.android.hardware.graphics.composer.drm_hwcomposer/"
G = "apex/com.google.cf.gralloc/"
V = "apex/com.google.cf.vulkan.pastel/"
ALLOC = "/bin/hw/android.hardware.graphics.allocator-V2-service"   # Pixel paths are kept: same SELinux label
HWC = "/bin/hw/android.hardware.composer.hwc3-service.pixel"
BINS = {ALLOC: G + "bin/hw/android.hardware.graphics.allocator-service.minigbm",
        HWC: C + "bin/hw/android.hardware.composer.hwc3-service.drm"}
LIBS = {"/lib64/hw/vulkan.pastel.so": V + "lib64/hw/vulkan.pastel.so",
        "/lib64/hw/mapper.minigbm.so": "vendor/lib64/hw/mapper.minigbm.so",
        "/lib64/libminigbm_gralloc.so": "vendor/lib64/libminigbm_gralloc.so",
        "/lib64/libminigbm_gralloc4_utils.so": G + "lib64/libminigbm_gralloc4_utils.so",
        "/lib64/android.hardware.graphics.allocator-V3-ndk.so": G + "lib64/android.hardware.graphics.allocator-V3-ndk.so",
        "/lib64/drm_hwcomposer_atom_reporter.so": C + "lib64/drm_hwcomposer_atom_reporter.so",
        "/lib64/liblz4.so": C + "lib64/liblz4.so"}
MAPPER_XML = "/etc/vintf/manifest/mapper.minigbm.xml"
# Mali: the GPU that does not exist here. Removing it makes the room.
REMOVE = ["/lib64/egl/libGLES_mali.so", "/lib/egl/libGLES_mali.so", "/lib64/hw/vulkan.mali.so", "/lib/hw/vulkan.mali.so"]
PROPS = {"ro.hardware.egl": "angle", "ro.hardware.vulkan": "pastel", "ro.hardware.gralloc": "minigbm",
         "ro.cpuvulkan.version": "4206592", "ro.opengles.version": "196609", "ro.hwui.use_vulkan": "false",
         "ro.surface_flinger.protected_contents": "false", "ro.surface_flinger.supports_background_blur": "0",
         "ro.surface_flinger.has_wide_color_display": "false", "ro.surface_flinger.has_HDR_display": "false",
         "ro.surface_flinger.use_color_management": "false", "ro.surface_flinger.enable_layer_caching": "false",
         "ro.sf.lcd_density": "160"}
# Undo patch_initrc.py's display switches (same length, edited in place).
ENABLE = {"vendor": [(b"hwc3-service.pixeX", b"hwc3-service.pixel"), (b"#tart bootanim", b"start bootanim")],
          "system": [(b"/system/bin/surfaceflingeX", b"/system/bin/surfaceflinger")]}

def run(*cmd, ok=(0,)):
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if r.returncode not in ok: sys.exit("%s failed (%d):\n%s" % (cmd[0], r.returncode, (r.stdout + r.stderr)[-3000:]))
    return r

def dfs(img, *commands, write=False):
    with tempfile.NamedTemporaryFile("w", delete=False) as f: f.write("\n".join(commands) + "\n")
    r = run("debugfs", *(["-w"] if write else []), "-f", f.name, img)
    os.unlink(f.name)
    bad = [l for l in r.stderr.splitlines() if l.strip() and not l.startswith("debugfs ")]
    return bad

def unshare_flag_off(img):
    """e2fsprogs will not write to a 'shared_blocks' image; clear the flag, e2fsck then gives each file its own copy."""
    with open(img, "r+b") as f:
        f.seek(1024); sb = bytearray(f.read(1024))
        ro = struct.unpack_from("<I", sb, 0x64)[0]
        struct.pack_into("<I", sb, 0x64, ro & ~0x4000)
        if ro & 0x400:  # metadata_csum: superblock checksum (crc32c)
            crc = 0xFFFFFFFF
            for b in sb[:0x3FC]:
                crc ^= b
                for _ in range(8): crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
            struct.pack_into("<I", sb, 0x3FC, crc)
        f.seek(1024); f.write(sb)

def replace_in(f, base, size, pairs):
    """Same-length byte replacements anywhere in a region. Returns the pairs found (old or already new)."""
    found, pos, tail = set(), 0, b""
    while pos < size:
        f.seek(base + pos); chunk = f.read(min(1 << 24, size - pos))
        buf = tail + chunk; start = base + pos - len(tail)
        for old, new in pairs:
            assert len(old) == len(new)
            if new in buf: found.add(new)
            i = buf.find(old)
            while i >= 0:
                f.seek(start + i); f.write(new); found.add(new); i = buf.find(old, i + 1)
        pos += len(chunk); tail = buf[-64:]
    return found

def main():
    if len(sys.argv) != 2: sys.exit(__doc__)
    disk = sys.argv[1]
    for tool in ("debugfs", "e2fsck"):
        if not shutil.which(tool): sys.exit("run this in WSL: %s not found (sudo apt install e2fsprogs)" % tool)
    parts = sorted(glob.glob(os.path.join(here, "gfx.zip.[0-9]*")))
    if len(parts) < 2: sys.exit("put gfx.zip.001 and gfx.zip.002 next to this script")
    z = zipfile.ZipFile(io.BytesIO(b"".join(open(p, "rb").read() for p in parts)))
    work = tempfile.mkdtemp(); j = lambda n: os.path.join(work, n)
    img, backup = j("vendor.img"), disk + ".vendor.orig"

    with open(disk, "rb") as f:
        base, size = pv["find_partition"](f, "vendor_a")
        if not os.path.exists(backup):
            print("saving the original vendor partition ->", backup)
            f.seek(base)
            with open(backup + ".tmp", "wb") as o:
                left = size
                while left:
                    b = f.read(min(left, 1 << 22)); o.write(b); left -= len(b)
            os.replace(backup + ".tmp", backup)
    shutil.copy(backup, img)

    sources = dict(BINS); sources.update(LIBS); sources[MAPPER_XML] = "vendor/etc/vintf/manifest/mapper.minigbm.xml"
    for i, src in enumerate(sources.values()):
        with open(j("new%d" % i), "wb") as o: o.write(z.read(src))

    # SELinux labels to copy, and the two text files to edit, read before anything changes.
    like = {p: p for p in BINS}
    like.update({p: "/lib64/hw/mapper.pixel.so" for p in LIBS})
    like[MAPPER_XML] = "/etc/vintf/manifest/hwc3-default.xml"
    like["/build.prop"] = "/build.prop"
    gralloc_xml = "/etc/vintf/manifest/manifest_gralloc_aidl2.xml"
    like[gralloc_xml] = gralloc_xml
    labels = {}
    for i, (p, src) in enumerate(like.items()):
        dfs(img, "ea_get -f %s %s security.selinux" % (j("label%d" % i), src))
        if not os.path.getsize(j("label%d" % i)) if os.path.exists(j("label%d" % i)) else True:
            sys.exit("no SELinux label on %s; nothing was changed" % src)
        labels[p] = j("label%d" % i)
    bad = dfs(img, "dump /build.prop " + j("build.prop"), "dump %s %s" % (gralloc_xml, j("gralloc.xml")))
    if bad: sys.exit("cannot read vendor: %s; nothing was changed" % bad)

    print("making room (removing Mali)")
    unshare_flag_off(img)
    dfs(img, *["rm " + p for p in REMOVE], write=True)
    print("giving every file its own blocks (e2fsck)")
    run("e2fsck", "-fy", img, ok=(0, 1))

    text = open(j("build.prop"), encoding="utf-8", errors="surrogateescape").read()
    text = "".join(l for l in text.splitlines(True) if l.split("=")[0].strip() not in PROPS)
    text = text.rstrip("\n") + "\n# Aether software graphics\n" + "".join("%s=%s\n" % kv for kv in PROPS.items())
    open(j("build.prop"), "w", encoding="utf-8", errors="surrogateescape").write(text)
    xml = open(j("gralloc.xml"), "rb").read()
    open(j("gralloc.xml"), "wb").write(xml.replace(b"<version>2</version>", b"<version>3</version>"))

    writes = [(p, j("new%d" % i)) for i, p in enumerate(sources)]
    writes += [("/build.prop", j("build.prop")), (gralloc_xml, j("gralloc.xml"))]
    cmds = []
    for path, src in writes:
        d, name = os.path.split(path)
        mode = "0100755" if path in BINS else "0100600" if path == "/build.prop" else "0100644"
        cmds += ["cd " + d, "rm " + name, "write %s %s" % (src, name), "sif %s mode %s" % (name, mode),
                 "sif %s uid 0" % name, "sif %s gid %d" % (name, 2000 if path in BINS else 0),
                 "ea_set -f %s %s security.selinux" % (labels[path], name)]
    print("writing %d files" % len(writes))
    dfs(img, *cmds, write=True)  # 'rm' of a new name complains; the comparison below is the real check
    for i, (path, src) in enumerate(writes):
        dfs(img, "dump %s %s" % (path, j("check")), "ea_get -f %s %s security.selinux" % (j("lcheck"), path))
        same = lambda a, b: os.path.exists(a) and open(a, "rb").read() == open(b, "rb").read()
        if not same(j("check"), src) or not same(j("lcheck"), labels[path]):
            sys.exit("could not write %s; disk.bin was not changed" % path)
        os.remove(j("check")); os.remove(j("lcheck"))
    run("e2fsck", "-fy", img, ok=(0, 1))
    run("e2fsck", "-fn", img)
    if os.path.getsize(img) != size: sys.exit("image size changed; disk.bin was not changed")

    with open(img, "r+b") as f:
        got = replace_in(f, 0, size, ENABLE["vendor"])
    missing = [n for _, n in ENABLE["vendor"] if n not in got]
    if missing: sys.exit("could not find %s; disk.bin was not changed" % missing)

    print("writing the vendor partition back")
    with open(disk, "r+b") as f:
        with open(img, "rb") as s:
            f.seek(base); shutil.copyfileobj(s, f, 1 << 22)
        sbase, ssize = pv["find_partition"](f, "system_a")
        if not replace_in(f, sbase, ssize, ENABLE["system"]): sys.exit("surfaceflinger line not found in system_a")
    shutil.rmtree(work)
    print("done: software graphics installed, SurfaceFlinger and bootanim re-enabled")

main()
