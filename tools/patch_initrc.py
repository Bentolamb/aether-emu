#!/usr/bin/env python3
"""Unblock post-fs-data / zygote-start IN PLACE inside disk.bin (pure Python, same-length edits).

  python patch_initrc.py out/disk.bin [--dry-run]

No KeyMint/Trusty exists in the emulator, so keystore2 and odsign never finish. init.rc waits on
props they would set (keystore.module_hash.sent, odsign.key.done, odsign.verification.done).
It also turns logcatd.rc into a logcat (warnings+, main/system/crash) -> console (UART) service,
so zygote/system_server errors become visible. vdc keymaster earlyBootEnded blocks ~2200 s of guest time (vold waits on dead keystore2); it becomes a setprop. We turn those waits into setprops and stop starting odsign.
It also stops netd restarts from killing zygote, and disables services for hardware we lack. Safe to run twice.
"""
import struct, sys

EDITS = [
    (b"wait_for_prop keystore.module_hash.sent true", b"setprop keystore.module_hash.sent true"),
    (b"wait_for_prop odsign.key.done 1", b"setprop odsign.key.done 1"),
    (b"wait_for_prop odsign.verification.done 1", b"setprop odsign.verification.done 1"),
    (b"exec - system system -- /system/bin/vdc keymaster earlyBootEnded", b"setprop keystore.early_boot_ended 1"),
    (b"\n    start odsign\n", b"\n    # odsign\n"),
]

import re
# Matches logcatd.rc's service block, original or patched by an earlier version, to its last line.
LOGCAT = re.compile(rb"service logcatd /system/bin/logcatd? [^\n]*\n(?:    [^\n]*\n)*?    oom_score_adjust -600\n")
# user build: init may not run logcat itself, so use the shell domain (like the "console" service).
LOGCAT_NEW = (b"service logcatd /system/bin/sh -c \"exec logcat -b main,system,crash -v brief *:W\"\n"
              b"    class core\n    console\n    user shell\n    group log readproc\n"
              b"    seclabel u:r:shell:s0\n")

# (partition, regex, same-length replacement builder). Disables crash-looping HW services.
CLS = lambda m: m.group(1) + b"xarly_hal"
RX = [
    ("vendor_a", rb"(service storageproxyd [^\n]*\n[^\n]*\n    class )early_hal", CLS),
    ("vendor_a", rb"(service vendor\.citadeld [^\n]*\n    class )early_hal", CLS),
    ("vendor_a", rb"(service vendor\.keymint-trusty [^\n]*\n[^\n]*\n    class )early_hal", CLS),
    ("vendor_a", rb"(\n    )restart( storageproxyd\n)", lambda m: m.group(1) + b"#estart" + m.group(2)),
    ("vendor_a", rb"(\n    )start( bootanim\n)", lambda m: m.group(1) + b"#tart" + m.group(2)),
    ("system_a", rb"(\n    )onrestart( restart --only-if-running zygote\n)", lambda m: m.group(1) + b"#nrestart" + m.group(2)),
    # netd dies now and then; don't let that kill zygote (and system_server with it).
    ("system_a", rb"(netd1shot above\n    )onrestart( restart zygote\n)", lambda m: m.group(1) + b"#nrestart" + m.group(2)),
]

# Services for hardware that isn't emulated: break the executable path so init can't start them...
for exe in (b"citadeld", b"android.hardware.weaver-service.citadel", b"android.hardware.oemlock-service.citadel",
            b"android.hardware.authsecret-service.citadel", b"android.hardware.security.secretkeeper.trusty",
            b"android.hardware.usb-service", b"android.hardware.thermal-service.pixel",
            b"android.hardware.neuralnetworks@service-darwinn-aidl"):
    RX.append(("vendor_a", rb"(service \S+ /vendor/bin/hw/)" + re.escape(exe) + rb"(\n)",
               lambda m: m.group(0)[:-2] + b"X\n"))
# Without a GPU these two only crash and restart. Undo when the display stack exists.
RX.append(("system_a", rb"(service surfaceflinger /system/bin/)surfaceflinger(\n)", lambda m: m.group(1) + b"surfaceflingeX" + m.group(2)))
RX.append(("vendor_a", rb"(service vendor\.hwcomposer-3 /vendor/bin/hw/android\.hardware\.composer\.hwc3-service\.pixe)l(\n)",
           lambda m: m.group(1) + b"X" + m.group(2)))
RX.append(("vendor_a", rb'<hal format="aidl">\s*<name>com\.google\.hardware\.pixel\.display</name>\s*<version>\d+</version>\s*<fqname>IDisplay/default</fqname>\s*</hal>',
           lambda m: re.sub(rb"[^\n]", b" ", m.group(0))))
# ...and remove their VINTF declarations so nothing waits for them.
for name, fq in ((b"authsecret", b"IAuthSecret/default"), (b"oemlock", b"IOemLock/default"),
                 (b"weaver", b"IWeaver/default"), (b"security.keymint", b"IKeyMintDevice/strongbox"),
                 (b"security.sharedsecret", b"ISharedSecret/strongbox"), (b"security.secretkeeper", b"ISecretkeeper/default"),
                 (b"usb", b"IUsb/default"), (b"thermal", b"IThermal/default"), (b"neuralnetworks", b"IDevice/google-edgetpu")):
    RX.append(("vendor_a", rb'<hal format="aidl">\s*<name>android\.hardware\.' + re.escape(name) +
               rb"</name>\s*(?:<version>\d+</version>\s*)?<fqname>" + re.escape(fq) + rb"</fqname>\s*</hal>",
               lambda m: re.sub(rb"[^\n]", b" ", m.group(0))))

def partitions(f):
    f.seek(512); h = f.read(92)
    if h[:8] != b"EFI PART": sys.exit("no GPT in disk.bin")
    lba = struct.unpack_from("<Q", h, 72)[0]; n, sz = struct.unpack_from("<II", h, 80)
    f.seek(lba * 512); raw = f.read(n * sz); out = {}
    for i in range(n):
        e = raw[i*sz:(i+1)*sz]
        if e[:16] == b"\0" * 16: continue
        a, b = struct.unpack_from("<QQ", e, 32)
        out[e[56:128].decode("utf-16le").rstrip("\0")] = (a * 512, (b - a + 1) * 512)
    return out

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    if not args: sys.exit(__doc__)
    with open(args[0], "r+b") as f:
        off, size = partitions(f)["system_a"]
        f.seek(off); buf = bytearray(f.read(size)); total = 0
        for old, new in EDITS:
            new = new.ljust(len(old))
            if len(new) != len(old): sys.exit("length mismatch: %r" % old)
            pos = 0; n = 0
            while True:
                i = buf.find(old, pos)
                if i < 0: break
                buf[i:i+len(old)] = new; pos = i + len(old); n += 1
            print("%-50s %d hit(s)" % (old.strip().decode(), n)); total += n
        m = LOGCAT.search(buf)
        if m:
            old = m.group(0); new = LOGCAT_NEW
            if len(new) > len(old): sys.exit("logcat replacement too long")
            new += b"\n" * (len(old) - len(new))  # keep the file length
            assert len(new) == len(old)
            buf[m.start():m.end()] = new; total += 1
            print("logcat -> UART service (logcatd.rc)  1 hit(s)")
        else:
            print("logcatd.rc: already patched or not found")
        if total and not dry:
            f.seek(off); f.write(bytes(buf))
        for part, rx, fn in RX:
            po, ps = partitions(f)[part]
            f.seek(po); pb = bytearray(f.read(ps)); n = 0
            for m in list(re.finditer(rx, bytes(pb))):
                new = fn(m)
                assert len(new) == len(m.group(0))
                pb[m.start():m.end()] = new; n += 1
            print("%-50s %d hit(s) [%s]" % (rx[:48].decode(errors="replace"), n, part))
            if n and not dry: f.seek(po); f.write(bytes(pb)); total += n
        print("dry run, nothing written" if dry else "done (%d edits)" % total)
main()
