import base64
import json
import os
import re
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(r"C:\Users\bento\Documents\AEoT")
SRC_JS = ROOT / "test_timer_patched.js"
SRC_WASM = ROOT / "test_timer_patched.wasm"
DST_JS = ROOT / "aeot_core.js"
DST_WASM = ROOT / "aeot_core.wasm"
SB3_PATH = ROOT / "AEoT_Shell.sb3"
BAK_PATH = ROOT / "AEoT_Shell.sb3.bak_pre_shell_fix_20261218_084201"
WELCOME_PATH = Path(r"C:\Users\bento\Downloads\welcome_stuff.txt")

assert SRC_JS.exists() and SRC_WASM.exists(), "Run build_and_test_timer.py first."
assert SB3_PATH.exists(), f"Missing {SB3_PATH}"

STAMP = datetime.now().strftime("%Y%m%d_%H%M%S")
if BAK_PATH.exists():
    shutil.copy2(BAK_PATH, ROOT / f"AEoT_Shell.sb3.bak_pre_promote_{STAMP}")

# 1) Promote verified core files
for src, dst in ((SRC_JS, DST_JS), (SRC_WASM, DST_WASM)):
    tmp = ROOT / f".{dst.name}.tmp_{STAMP}"
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)
    print(f"[OK] Promoted {src.name} -> {dst.name} ({dst.stat().st_size:,} B)")

# 2) Build welcome ASCII list from welcome_stuff.txt (or canonical fallback)
if WELCOME_PATH.exists():
    lines = [ln.strip() for ln in WELCOME_PATH.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip().isdigit()]
    welcome_codes = [int(x) for x in lines]
else:
    welcome_text = "Welcome to Aether Emulator!\nMade by Bento (GitHub: @bentolamb)\n\n"
    welcome_codes = list(welcome_text.encode("utf-8"))

new_js = DST_JS.read_text(encoding="utf-8", errors="replace")
new_wasm_b64 = base64.b64encode(DST_WASM.read_bytes()).decode("ascii")

B64_RE = re.compile(r"[A-Za-z0-9+/=]{256,}")
def decode_b64(s: str) -> bytes:
    clean = re.sub(r"\s+", "", s)
    return base64.b64decode(clean + ("=" * ((-len(clean)) % 4)), validate=False)

# Start from the pre-shell-fix backup so we keep the Terminal UI & extension wrapper intact
source_sb3 = BAK_PATH if BAK_PATH.exists() else SB3_PATH
with zipfile.ZipFile(source_sb3, "r") as zf:
    proj = json.loads(zf.read("project.json").decode("utf-8"))
    other_entries = [(info, zf.read(info.filename)) for info in zf.infolist() if info.filename != "project.json"]

patched_blobs = 0
def patch_val(val):
    global patched_blobs
    if isinstance(val, list):
        return [patch_val(x) for x in val]
    if isinstance(val, dict):
        return {k: patch_val(v) for k, v in val.items()}
    if not isinstance(val, str):
        return val

    def _sub(m: re.Match) -> str:
        global patched_blobs
        b64_str = m.group(0)
        dec = decode_b64(b64_str)
        txt = dec.decode("utf-8", errors="ignore")
        if b"\x00asm" in dec or ("Scratch" in txt and ("aeot" in txt.lower() or "wasm" in txt.lower() or "WebAssembly" in txt)):
            updated_txt = txt
            for em in reversed(list(B64_RE.finditer(txt))):
                edec = decode_b64(em.group(0))
                if len(edec) >= 8 and edec[:4] == b"\x00asm":
                    updated_txt = updated_txt[: em.start(0)] + new_wasm_b64 + updated_txt[em.end(0) :]
            marker = "\n/* AEOT_UPDATED_CORE */\n"
            shim = (
                f"{marker}"
                f"globalThis.__AEOT_NEW_WASM_B64 = {json.dumps(new_wasm_b64)};\n"
                f"{new_js}\n"
            )
            updated_txt = (updated_txt.split(marker, 1)[0] if marker in updated_txt else updated_txt) + shim
            patched_blobs += 1
            return base64.b64encode(updated_txt.encode("utf-8")).decode("ascii")
        return b64_str

    return B64_RE.sub(_sub, val)

proj = patch_val(proj)
assert patched_blobs > 0, "No embedded AEoT core/extension blob found in source SB3."

# Store welcome ASCII codes on Stage variables if a matching variable exists (non-destructive)
for target in proj.get("targets", []):
    if target.get("isStage"):
        for vid, var in target.get("variables", {}).items():
            if isinstance(var, list) and var and str(var[0]).lower() in ("welcome_ascii", "welcome_codes"):
                var[1] = json.dumps(welcome_codes)

serialized = json.dumps(proj, ensure_ascii=False, separators=(",", ":"))
json.loads(serialized)

with tempfile.TemporaryDirectory() as tmp:
    staged = Path(tmp) / "next.sb3"
    with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        zout.writestr("project.json", serialized.encode("utf-8"))
        for info, data in other_entries:
            zout.writestr(info, data)
    tmp_sb3 = ROOT / f".{SB3_PATH.name}.tmp_{STAMP}"
    shutil.copy2(staged, tmp_sb3)
    os.replace(tmp_sb3, SB3_PATH)

print(f"[OK] Updated {SB3_PATH.name} ({SB3_PATH.stat().st_size:,} B), blobs_patched={patched_blobs}, welcome_bytes={len(welcome_codes)}")
