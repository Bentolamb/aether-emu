#!/usr/bin/env node
// Time the core inside an extension file, outside TurboWarp.
//   node tools/bench_core.js aeot_standalone_ext.js [tools/bench.bin]
const fs = require("fs"), path = require("path");
const ext = process.argv[2], bin = process.argv[3] || path.join(__dirname, "bench.bin");
if (!ext) { console.log("usage: node bench_core.js aeot_standalone_ext.js [bench.bin]"); process.exit(1); }
const text = fs.readFileSync(ext, "utf8");
const grab = (name) => JSON.parse(text.match(new RegExp("^const " + name + " = (.*);\\r?$", "m"))[1]);
const create = new Function("require", "__dirname", "__filename", grab("EMBEDDED_CORE_JS") + ";return createAEoTCore")(require, __dirname, __filename);
const wasm = Buffer.from(grab("EMBEDDED_WASM_B64"), "base64");

async function run(cache, jit) {
  const M = await new Promise((resolve, reject) => {
    const p = create({ noInitialRun: true, print: () => {}, printErr: () => {},
      instantiateWasm: (imports, done) => {
        WebAssembly.instantiate(wasm, imports).then((r) => done(r.instance, r.module), reject);
        return {};
      } });
    p.then((m) => resolve({ m }), reject);
  }).then((x) => x.m);
  if ((cache && !M._aeot_dec_set) || (jit && !M._aeot_jit_set)) return "not in this core";
  M._aeot_init(0n);
  M._aeot_set_ram_size(0x20000000n);
  if (cache) M._aeot_dec_set(1);
  if (jit) M._aeot_jit_set(1);
  const out = M._malloc(4096);
  // pointer arguments are BigInt in the 64-bit core, Number in a 32-bit one
  let P = (v) => BigInt(v);
  try { M._aeot_uart_pop(P(out), 0); } catch (e) { P = (v) => Number(v); }
  const data = fs.readFileSync(bin), p = M._malloc(data.length);
  M.HEAPU8.set(data, Number(p));
  M._aeot_load_blob(0, P(p), data.length, 0x40000000n);
  let code = 0, steps = 0, text = "";
  const t0 = performance.now();
  while (!code && performance.now() - t0 < 120000) {
    code = Number(M._aeot_step(1000000));
    for (let n; (n = Number(M._aeot_uart_pop(P(out), 4096))); )
      text += Buffer.from(M.HEAPU8.subarray(Number(out), Number(out) + n)).toString();
    steps = (M._aeot_steps_hi() >>> 0) * 4294967296 + (M._aeot_steps_lo() >>> 0);
  }
  const secs = (performance.now() - t0) / 1000;
  return `${(steps / secs / 1e6).toFixed(0)} MOPS (${secs.toFixed(1)} s, check ${text.trim().slice(-8)})`;
}

(async () => {
  for (const [name, cache, jit] of [["interpreter", 0, 0], ["decode cache", 1, 0], ["JIT", 0, 1], ["cache + JIT", 1, 1]])
    console.log(name.padEnd(13), await run(cache, jit));
})().catch((e) => console.error(String(e)));
