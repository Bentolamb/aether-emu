import re
import subprocess
from pathlib import Path

ROOT = Path(r"C:\Users\bento\Documents\AEoT")
cpp_path = ROOT / "virt_boot.cpp"
cpp = cpp_path.read_text(encoding="utf-8")

m_main = re.search(r"(?m)^int\s+main\s*\(", cpp)
assert m_main, "Could not locate int main("
main_idx = m_main.start()

if "aeot_step_once" not in cpp:
    # Find the while loop inside main()
    m_while = re.search(
        r"([ \t]*)while\s*\((?:max_steps\s*==\s*0\s*\|\|\s*)?steps\s*<\s*max_steps\)\s*\{",
        cpp[main_idx:],
    )
    assert m_while, "Could not locate main while loop"
    w_start = main_idx + m_while.start()
    w_body_start = main_idx + m_while.end()

    # Brace-match the while loop to find its closing brace
    depth = 1
    i = w_body_start
    while i < len(cpp) and depth > 0:
        if cpp[i] == "{":
            depth += 1
        elif cpp[i] == "}":
            depth -= 1
        i += 1
    assert depth == 0, "Unbalanced braces in main while loop"
    w_end = i  # index right after closing '}'

    inner_body = cpp[w_body_start:w_end - 1].strip("\r\n")

    # If inner_body isn't already calling aeot_step_once, wrap it into aeot_step_once()
    if "aeot_step_once(" not in inner_body:
        patched_body = inner_body.replace(
            "break;", 'stop_reason = "loop break"; return 1;'
        )
        helper = f"""
static int aeot_step_once(std::string& stop_reason) {{
#ifdef AEOT_WASM
    if (wasm_halted) {{ stop_reason = "halted"; return 1; }}
#endif
{patched_body}
    return 0;
}}
"""
        cpp = cpp[:main_idx] + helper + "\n" + cpp[main_idx:]
        # Re-locate w_start / w_end after inserting helper
        main_idx = re.search(r"(?m)^int\s+main\s*\(", cpp).start()
        m_while = re.search(
            r"([ \t]*)while\s*\((?:max_steps\s*==\s*0\s*\|\|\s*)?steps\s*<\s*max_steps\)\s*\{",
            cpp[main_idx:],
        )
        indent = m_while.group(1)
        ws = main_idx + m_while.start()
        wbs = main_idx + m_while.end()
        d = 1
        j = wbs
        while j < len(cpp) and d > 0:
            if cpp[j] == "{":
                d += 1
            elif cpp[j] == "}":
                d -= 1
            j += 1
        replacement_loop = (
            f"{indent}while (max_steps == 0 || steps < max_steps) {{\n"
            f"{indent}    if (aeot_step_once(reason) != 0) break;\n"
            f"{indent}}}"
        )
        cpp = cpp[:ws] + replacement_loop + cpp[j:]

    # Wire aeot_step(uint32_t budget) to call aeot_step_once()
    placeholder = """        // Single-step hook: wire to your step body or call native loop
        ++steps;
        ++ran;"""
    real_call = """        if (aeot_step_once(wasm_last_reason) != 0) {
            wasm_halted = true;
            return 2;
        }
        ++ran;"""
    if placeholder in cpp:
        cpp = cpp.replace(placeholder, real_call, 1)

    cpp_path.write_text(cpp, encoding="utf-8")
    print("[+] Wired aeot_step_once() cleanly into virt_boot.cpp")
else:
    print("[=] aeot_step_once() already present")

cmd = (
    r'call C:\Users\bento\Documents\emsdk\emsdk_env.bat && '
    r'emcc -O3 -sMODULARIZE=1 -sEXPORT_NAME=createAEoTCore '
    r'-sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=335544320 '
    r'-sEXPORTED_RUNTIME_METHODS="[\'ccall\',\'cwrap\',\'HEAPU8\']" '
    r'-sEXPORTED_FUNCTIONS="[\'_aeot_init\',\'_aeot_load_blob\',\'_aeot_uart_push\',\'_aeot_uart_pop\',\'_aeot_step\',\'_aeot_steps\',\'_aeot_ram_ptr\',\'_aeot_ram_size\',\'_malloc\',\'_free\']" '
    r'-DAEOT_WASM virt_boot.cpp -o aeot_core.js'
)
print("[+] Running emcc...")
res = subprocess.run(["cmd.exe", "/c", cmd], cwd=str(ROOT), text=True, capture_output=True)
print(res.stdout)
if res.stderr:
    print(res.stderr)
print("Return code:", res.returncode)
