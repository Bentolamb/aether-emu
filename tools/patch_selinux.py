#!/usr/bin/env python3
"""Keep SELinux permissive: patch the kernel so that writing 1 to selinuxfs "enforce" does nothing.

  python patch_selinux.py path/to/Image        (keeps Image.enforcing; safe to run again)

Android's release init always switches enforcing on, whatever androidboot.selinux says.
Denials are still logged (permissive=1) but nothing is blocked. To undo, restore Image.enforcing.
"""
import os, shutil, struct, sys

# In sel_write_enforce():  cmp w8,#0 ; cset w8,ne ; str w8,[sp,#4] ; ldrb w22,[x21] ; cmp w8,w22
OLD = struct.pack("<5I", 0x7100011F, 0x1A9F07E8, 0xB90007E8, 0x394002B6, 0x6B16011F)
NEW = struct.pack("<5I", 0x7100011F, 0x2A1F03E8, 0xB90007E8, 0x394002B6, 0x6B16011F)  # mov w8, wzr

def main():
    if len(sys.argv) != 2: sys.exit(__doc__)
    path = sys.argv[1]
    data = open(path, "rb").read()
    if data.count(NEW) == 1 and OLD not in data: print("already permissive:", path); return
    if data.count(OLD) != 1: sys.exit("did not find the SELinux switch exactly once; nothing was changed")
    if not os.path.exists(path + ".enforcing"): shutil.copy(path, path + ".enforcing")
    open(path, "wb").write(data.replace(OLD, NEW))
    print("patched: SELinux stays permissive in", path)

main()
