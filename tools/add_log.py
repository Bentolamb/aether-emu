#!/usr/bin/env python3
"""Send Android's logcat errors and crash reports to the serial console. Run in WSL, after install_gfx.py.

  python3 add_log.py /mnt/c/Users/bento/out/disk.bin

Adds /vendor/etc/init/aether_log.rc. Needs install_gfx.py and patch_vendor.py next to it. Safe to run again.
"""
import os, shutil, struct, sys, tempfile

here = os.path.dirname(os.path.abspath(__file__))
gx = {"__file__": os.path.join(here, "install_gfx.py"), "__name__": "gx"}
exec(open(gx["__file__"], encoding="utf-8").read().split("\ndef main():")[0], gx)
pv, dfs, run = gx["pv"], gx["dfs"], gx["run"]

RC = b"""service aether_log /system/bin/logcat -b crash,main,system -v brief *:E SurfaceFlinger:I RenderEngine:I libEGL:I vulkan:I drmhwc:I minigbm:I SensorService:V SensorDevice:V AidlSensorHalWrapper:V HidlSensorHalWrapper:V SystemServerTiming:V
    class core
    console
    user logd
    group log
    seclabel u:r:shell:s0

# "core" only starts at the boot stage, which comes after SurfaceFlinger: start it earlier by hand.
on late-fs
    start aether_log
    start aether_stack

# Debugging: print the sensor-related stacks from system_server's saved traces.
service aether_stack /system/bin/sh /vendor/etc/aether_stack.sh
    class core
    console
    user root
    group root
    seclabel u:r:shell:s0
    oneshot
"""
SH = b"""# Print the threads that matter for the sensor service from the traces the watchdog saves in /data/anr.
seen=" "
i=0
while [ $i -lt 200 ]; do
    sleep 60
    i=$((i+1))
    for f in /data/anr/*; do
        [ -s "$f" ] || continue
        key="$f:$(wc -c < "$f")"
        case "$seen" in *" $key "*) continue ;; esac
        seen="$seen$key "
        echo "AETHER trace $key"
        awk 'BEGIN { RS = ""; FS = "\\n" } /system-server-init|libsensorservice|startSensorService|startHidlServices|"main" / { for (n = 1; n <= NF; n++) print "AE| " $n; print "AE|" }' "$f"
        echo "AETHER end of $f"
    done
done
"""
LIKE = "/etc/init/android.hardware.graphics.allocator2-aidl-service.rc"

def main():
    if len(sys.argv) != 2: sys.exit(__doc__)
    disk = sys.argv[1]
    work = tempfile.mkdtemp(); j = lambda n: os.path.join(work, n)
    img = j("vendor.img")
    with open(disk, "rb") as f:
        base, size = pv["find_partition"](f, "vendor_a")
        f.seek(base)
        with open(img, "wb") as o:
            left = size
            while left:
                b = f.read(min(left, 1 << 22)); o.write(b); left -= len(b)
    with open(img, "rb") as f:
        f.seek(1024 + 0x64)
        if struct.unpack("<I", f.read(4))[0] & 0x4000: sys.exit("run install_gfx.py first; nothing was changed")

    dfs(img, "ea_get -f %s %s security.selinux" % (j("label"), LIKE))
    if not os.path.isfile(j("label")) or not os.path.getsize(j("label")): sys.exit("no SELinux label to copy; nothing was changed")
    with open(j("rc"), "wb") as o: o.write(RC)
    dfs(img, "cd /etc/init", "rm aether_log.rc", "write %s aether_log.rc" % j("rc"), "sif aether_log.rc mode 0100644",
        "sif aether_log.rc uid 0", "sif aether_log.rc gid 0", "ea_set -f %s aether_log.rc security.selinux" % j("label"), write=True)
    with open(j("sh"), "wb") as o: o.write(SH)
    dfs(img, "cd /etc", "rm aether_stack.sh", "write %s aether_stack.sh" % j("sh"), "sif aether_stack.sh mode 0100644",
        "sif aether_stack.sh uid 0", "sif aether_stack.sh gid 0", "ea_set -f %s aether_stack.sh security.selinux" % j("label"), write=True)
    dfs(img, "dump /etc/aether_stack.sh " + j("check_sh"))
    if not os.path.isfile(j("check_sh")) or open(j("check_sh"), "rb").read() != SH: sys.exit("could not write the script; disk.bin was not changed")
    dfs(img, "dump /etc/init/aether_log.rc " + j("check"))
    if not os.path.isfile(j("check")) or open(j("check"), "rb").read() != RC: sys.exit("could not write the file; disk.bin was not changed")
    run("e2fsck", "-fn", img)

    with open(disk, "r+b") as f, open(img, "rb") as s:
        f.seek(base); shutil.copyfileobj(s, f, 1 << 22)
    shutil.rmtree(work)
    print("done: logcat errors will show on the console")

main()
