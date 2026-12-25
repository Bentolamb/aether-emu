#!/usr/bin/env python3
"""Make the kernel say why it rejects a screen setup. Diagnostic only. Runs on Windows, no WSL.

  python drmdebug_dtb.py C:\\Users\\you\\out\\aether.dtb          turn on
  python drmdebug_dtb.py C:\\Users\\you\\out\\aether.dtb --off    turn off

Adds two kernel options to the DTB's bootargs. Needs: pip install fdt. Safe to run again.
"""
import sys, fdt

OPTS = ["drm.debug=0x14", "ignore_loglevel"]

def main():
    off = sys.argv[2:] == ["--off"]
    if len(sys.argv) != (3 if off else 2): sys.exit(__doc__)
    with open(sys.argv[1], "rb") as f: d = fdt.parse_dtb(f.read())
    args = d.get_node("chosen").get_property("bootargs")
    if args is None: sys.exit("no bootargs in this DTB; nothing was changed")
    words = [w for w in args.value.split() if w not in OPTS] + ([] if off else OPTS)
    args.data[:] = [" ".join(words)]
    with open(sys.argv[1], "wb") as f: f.write(d.to_dtb(version=17))
    print("bootargs:", " ".join(words))

main()
