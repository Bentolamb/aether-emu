#!/usr/bin/env python3
"""One step: install the software KeyMint into disk.bin and add the screen to your project.

  python aether_update.py [Init_new.sb3] [disk.bin]

Writes <project>_screen.sb3 next to the project (your file is not changed). disk.bin is changed in place.
Downloads the other files it needs from the repo.
"""
import base64, json, os, subprocess, sys, urllib.request, zipfile

REPO = "https://raw.githubusercontent.com/Bentolamb/aether-emu/12b2fc9c4012075abfc1e907e2c5a0a534c91d61/"
NEED = {"patch_vendor.py": "tools/patch_vendor.py", "install_keymint.py": "tools/install_keymint.py",
        "keymint.zip": "keymint.zip", "aether_screen.js": "aether_screen.js"}
HOME = os.path.expanduser("~")

def find(name, *places):
    for p in places:
        if p and os.path.isfile(p): return p
    sys.exit("can't find %s; pass its full path (looked in: %s)" % (name, ", ".join(p for p in places if p)))

def add_screen(src, js):
    out = os.path.splitext(src)[0] + "_screen.sb3"
    with zipfile.ZipFile(src) as z:
        project = json.loads(z.read("project.json"))
        ext = project.setdefault("extensions", [])
        if "aetherScreen" not in ext: ext.append("aetherScreen")
        project.setdefault("extensionURLs", {})["aetherScreen"] = \
            "data:text/javascript;base64," + base64.b64encode(js).decode()
        blocks = next(t for t in project["targets"] if t["isStage"])["blocks"]
        # a small script that uses the extension, so TurboWarp loads it and keeps it when you save
        blocks["aetherScreenHat"] = {"opcode": "event_whenflagclicked", "next": "aetherScreenShow", "parent": None,
                                     "inputs": {}, "fields": {}, "shadow": False, "topLevel": True, "x": 20, "y": 20}
        blocks["aetherScreenShow"] = {"opcode": "aetherScreen_showTerminal", "next": None, "parent": "aetherScreenHat",
                                      "inputs": {}, "fields": {}, "shadow": False, "topLevel": False}
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as o:
            for n in z.namelist():
                o.writestr(n, json.dumps(project) if n == "project.json" else z.read(n))
    return out

def main():
    sb3 = find("Init_new.sb3", sys.argv[1] if len(sys.argv) > 1 else None, "Init_new.sb3",
               os.path.join(HOME, "Aether_Emulator_Android", "Init_new.sb3"), os.path.join(HOME, "Downloads", "Init_new.sb3"))
    disk = find("disk.bin", sys.argv[2] if len(sys.argv) > 2 else None, os.path.join(HOME, "out", "disk.bin"), "disk.bin")
    work = "aether_update_files"; os.makedirs(work, exist_ok=True)
    for name, path in NEED.items():
        print("downloading", name)
        urllib.request.urlretrieve(REPO + path, os.path.join(work, name))
    print("\nKeyMint ->", disk)
    subprocess.check_call([sys.executable, os.path.join(work, "install_keymint.py"), disk, os.path.join(work, "keymint.zip")])
    with open(os.path.join(work, "aether_screen.js"), "rb") as f:
        out = add_screen(sb3, f.read())
    print("\nscreen ->", out, "\nOpen that file in TurboWarp and load the new disk.bin.")

main()
