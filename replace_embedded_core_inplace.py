import base64
import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(r"C:\Users\bento\Documents\AEoT")
SB3 = ROOT / "AEoT_Shell.sb3"
BAK = ROOT / "AEoT_Shell.sb3.bak_before_core_replace"
CORE_JS = ROOT / "aeot_core.js"
CORE_WASM = ROOT / "aeot_core.wasm"

assert SB3.exists(), f"Missing {SB3}"
assert CORE_JS.exists(), f"Missing {CORE_JS}"
assert CORE_WASM.exists(), f"Missing {CORE_WASM}"

if not BAK.exists():
    shutil.copy2(SB3, BAK)
    print(f"[OK] Backup created: {BAK.name}")

new_js_text = CORE_JS.read_text(encoding="utf-8", errors="replace")
new_wasm_b64 = base64.b64encode(CORE_WASM.read_bytes()).decode("ascii")

with zipfile.ZipFile(SB3, "r") as zin:
    entries = [(info, zin.read(info.filename)) for info in zin.infolist()]

proj_idx = next(i for i, (info, _) in enumerate(entries) if info.filename == "project.json")
proj_info, proj_bytes = entries[proj_idx]
proj = json.loads(proj_bytes.decode("utf-8"))

ext_urls = proj.get("extensionURLs") or {}
url = ext_urls.get("aeotStandalone")
assert isinstance(url, str) and ";base64," in url, "extensionURLs.aeotStandalone is not a base64 data URL"

prefix, b64_data = url.split(";base64,", 1)
ext_js = base64.b64decode(re.sub(r"\s+", "", b64_data)).decode("utf-8", errors="replace")

# 1) Replace EMBEDDED_CORE_JS assignment (double-quoted, single-quoted, or template literal)
js_patterns = [
    r'(const\s+EMBEDDED_CORE_JS\s*=\s*)"(?:\\.|[^"\\])*"',
    r"(const\s+EMBEDDED_CORE_JS\s*=\s*)'(?:\\.|[^'\\])*'",
    r"(const\s+EMBEDDED_CORE_JS\s*=\s*)`(?:\\.|[^`\\])*`",
]
replaced_js = False
for pat in js_patterns:
    new_ext_js, count = re.subn(
        pat,
        lambda m: m.group(1) + json.dumps(new_js_text),
        ext_js,
        count=1,
        flags=re.DOTALL,
    )
    if count > 0:
        ext_js = new_ext_js
        replaced_js = True
        break

assert replaced_js, "Could not locate EMBEDDED_CORE_JS assignment inside aeotStandalone."

# 2) Replace embedded Wasm base64 constant if present
wasm_patterns = [
    r'((?:const|let|var)\s+EMBEDDED_(?:CORE_)?WASM_B64\s*=\s*)"[^"]*"',
    r'((?:const|let|var)\s+EMBEDDED_(?:CORE_)?WASM_B64\s*=\s*)\'[^\']*\'',
]
replaced_wasm = False
for pat in wasm_patterns:
    new_ext_js, count = re.subn(
        pat,
        lambda m: f'{m.group(1)}"{new_wasm_b64}"',
        ext_js,
        count=1,
        flags=re.DOTALL,
    )
    if count > 0:
        ext_js = new_ext_js
        replaced_wasm = True
        break

new_url = prefix + ";base64," + base64.b64encode(ext_js.encode("utf-8")).decode("ascii")
proj["extensionURLs"]["aeotStandalone"] = new_url

# Preserve original formatting/stage fields; only serialize the updated dict
updated_proj_bytes = json.dumps(proj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

with tempfile.TemporaryDirectory() as td:
    staged = Path(td) / "patched.sb3"
    with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for info, data in entries:
            payload = updated_proj_bytes if info.filename == "project.json" else data
            zout.writestr(info, payload)
    tmp_out = ROOT / ".AEoT_Shell.sb3.tmp_inplace"
    shutil.copy2(staged, tmp_out)
    os.replace(tmp_out, SB3)

print(f"[OK] Patched aeotStandalone in place (replaced_js={replaced_js}, replaced_wasm={replaced_wasm})")
print(f"[OK] AEoT_Shell.sb3 size: {SB3.stat().st_size:,} B")
