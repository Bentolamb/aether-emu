#!/usr/bin/env python3
"""Rebuild the Aether WASM core and re-embed it. Windows/Linux/macOS, Python only.

  python tools/rebuild_core.py                       # build core, update extension in repo
  python tools/rebuild_core.py --sb3 MyShell.sb3     # also write MyShell_new.sb3 with the new extension
  python tools/rebuild_core.py --embed-only          # skip compiling, just re-embed existing aeot_core.js/.wasm

Needs emscripten (em++) on PATH, or emsdk at C:\\Users\\bento\\Documents\\emsdk (emsdk_env.bat is called).
Run from anywhere; the repo root is found relative to this file.
"""
import argparse, base64, io, json, os, re, shutil, subprocess, sys, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE if (HERE / "virt_boot_wasm.cpp").exists() else HERE.parent  # flat folder or repo tools/
EMSDK_WIN = Path(r"C:\Users\bento\Documents\emsdk")

EXPORTS = ["_aeot_init", "_aeot_set_ram_size", "_aeot_load_blob", "_aeot_uart_push", "_aeot_uart_pop",
           "_aeot_step", "_aeot_steps", "_aeot_steps_lo", "_aeot_steps_hi", "_aeot_pc_lo", "_aeot_pc_hi",
           "_aeot_halted", "_aeot_last_error",
           "_aeot_fb_serial", "_aeot_fb_width", "_aeot_fb_height", "_aeot_fb_copy", "_malloc", "_free",
           "_aeot_jit_set", "_aeot_jit_on", "_aeot_jit_blocks", "_aeot_jit_share",
           "_aeot_dec_set", "_aeot_dec_on", "_aeot_dec_share"]
FLAGS = ["-O3", "-std=c++17", "-DAEOT_WASM", "-fwasm-exceptions", "-sMODULARIZE=1", "-sEXPORT_NAME=createAEoTCore",
         "-sMEMORY64=1", "-sALLOW_MEMORY_GROWTH=1", "-sINITIAL_MEMORY=335544320", "-sMAXIMUM_MEMORY=8gb",
         "-sEXPORTED_RUNTIME_METHODS=ccall,cwrap,HEAPU8,UTF8ToString,wasmMemory,wasmTable",
         "-sALLOW_TABLE_GROWTH=1",
         "-sEXPORTED_FUNCTIONS=" + ",".join(EXPORTS), "-sENVIRONMENT=web,worker,node"]

def build():
    src = ROOT / "virt_boot_wasm.cpp"
    out = ROOT / "aeot_core.js"
    args = ["em++", *FLAGS, str(src), "-o", str(out)]
    if shutil.which("em++") is None:
        if os.name == "nt" and (EMSDK_WIN / "emsdk_env.bat").exists():
            bat = ROOT / "_build_core.bat"
            bat.write_text('@echo off\r\ncall "%s\\emsdk_env.bat" >nul\r\n%s\r\nexit /b %%errorlevel%%\r\n'
                           % (EMSDK_WIN, subprocess.list2cmdline(args)))
            try:
                r = subprocess.run(["cmd.exe", "/c", str(bat)], cwd=ROOT)
            finally:
                bat.unlink(missing_ok=True)
        else:
            sys.exit("em++ not found. Install emsdk (https://emscripten.org) and activate it, or put em++ on PATH.")
    else:
        r = subprocess.run(args, cwd=ROOT)
    if r.returncode != 0:
        sys.exit("em++ failed")
    print("built", out, (ROOT / "aeot_core.wasm").stat().st_size, "B wasm")

def embed_ext():
    js = (ROOT / "aeot_core.js").read_text(encoding="utf-8")
    b64 = base64.b64encode((ROOT / "aeot_core.wasm").read_bytes()).decode("ascii")
    p = ROOT / "aeot_standalone_ext.js"
    raw = p.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.split(nl)
    n = 0
    for i, l in enumerate(lines):
        if l.startswith("const EMBEDDED_CORE_JS = "):
            lines[i] = "const EMBEDDED_CORE_JS = " + json.dumps(js) + ";"; n += 1
        elif l.startswith("const EMBEDDED_WASM_B64 = "):
            lines[i] = "const EMBEDDED_WASM_B64 = " + json.dumps(b64) + ";"; n += 1
    if n != 2:
        sys.exit("could not find the two EMBEDDED_* lines in aeot_standalone_ext.js")
    p.write_bytes(nl.join(lines).encode("utf-8"))
    print("updated", p)

def update_sb3(sb3):
    sb3 = Path(sb3)
    ext = (ROOT / "aeot_standalone_ext.js").read_bytes()
    url = "data:text/javascript;base64," + base64.b64encode(ext).decode("ascii")
    out = sb3.with_name(sb3.stem + "_new.sb3")
    with zipfile.ZipFile(sb3) as zi, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
        for it in zi.infolist():
            data = zi.read(it.filename)
            if it.filename == "project.json":
                j = json.loads(data)
                if "aeotStandalone" not in j.get("extensionURLs", {}):
                    sys.exit("sb3 has no extensionURLs.aeotStandalone")
                j["extensionURLs"]["aeotStandalone"] = url
                screen = ROOT / "aether_screen.js"
                if screen.exists() and "aetherScreen" in j["extensionURLs"]:
                    j["extensionURLs"]["aetherScreen"] = "data:text/javascript;base64," + base64.b64encode(screen.read_bytes()).decode("ascii")
                    print("updated the screen extension")
                data = json.dumps(j, separators=(",", ":")).encode("utf-8")
            zo.writestr(it, data)
    print("wrote", out)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sb3"); ap.add_argument("--embed-only", action="store_true")
    a = ap.parse_args()
    if not a.embed_only: build()
    embed_ext()
    if a.sb3: update_sb3(a.sb3)
