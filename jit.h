// Experimental basic-block JIT (ARM64 -> WebAssembly). Off unless aeot_jit_set(1).
//
// A block is translated once it has been entered HOT times. A branch back to its own start loops inside it. It only holds instructions that cannot
// change CPU mode or take exceptions by themselves: integer ALU, branches, integer loads/stores. A load or
// store that is not a plain TLB hit on RAM makes the block stop *before* that instruction, so faults and
// MMIO always happen in the interpreter. Each entry re-checks the guest code bytes, so self-modifying or
// reloaded code needs no invalidation hooks. Only used while the MMU is on. Guest code is position
// independent here: PC-relative values come from the PC read at block entry.
#include <emscripten.h>
#include <cstddef>

EM_JS(int, aeot_jit_compile, (double ptr, int len, int slot), {
  try {
    var mod = new WebAssembly.Module(HEAPU8.slice(ptr, ptr + len));
    var fn = new WebAssembly.Instance(mod, { e: { m: wasmMemory } }).exports.f;
    var idx = slot;
    if (!idx) { try { idx = wasmTable.grow(1); } catch (e) { idx = Number(wasmTable.grow(BigInt(1))); } }
    try { wasmTable.set(idx, fn); } catch (e) { wasmTable.set(BigInt(idx), fn); }
    return idx;
  } catch (e) { console.warn("Aether JIT disabled:", e); return -1; }
});

namespace jit {

static constexpr uint32_t HOT = 1000, LOOP_LIMIT = 2000, MAX_N = 32, CACHE = 1u << 16, MAX_SLOTS = 20000;
static bool on = false, ptr64 = sizeof(void*) == 8;
static uint64_t compiled = 0, runs = 0, insns = 0;

struct Entry { uint64_t key; uint32_t hits; int32_t fn; uint32_t n; uint32_t words[MAX_N]; };
static std::vector<Entry> cache;
static std::vector<int> free_slots;
static uint32_t live = 0;

static void flush() {
    for (auto& e : cache) { if (e.fn > 0) free_slots.push_back(e.fn); e = Entry{M64, 0, 0, 0, {}}; }
    live = 0;
}

enum : uint8_t { A = 1, B, R, VA, PCL = 0, EP = 5, HP = 6, DONE = 7 };   // locals
enum : uint8_t {
    EQZ32 = 0x45, EQ32 = 0x46, ADD32 = 0x6A, AND32 = 0x71, OR32 = 0x72, XOR32 = 0x73, MUL32 = 0x6C, SHL32 = 0x74,
    SHRU32 = 0x76, ROTR32 = 0x78, EQZ = 0x50, EQ = 0x51, NE = 0x52, LTS = 0x53, LTU = 0x54, GEU = 0x5A,
    ADD = 0x7C, SUB = 0x7D, MUL = 0x7E, AND = 0x83, OR = 0x84, XOR = 0x85, SHL = 0x86, SHRS = 0x87, SHRU = 0x88,
    ROTR = 0x8A, WRAP = 0xA7, EXTS = 0xAC, EXTU = 0xAD, EXT8 = 0xC2, EXT16 = 0xC3, EXT32 = 0xC4,
    L32 = 0x28, L64 = 0x29, L8S = 0x30, L8U = 0x31, L16S = 0x32, L16U = 0x33, L32S = 0x34, L32U = 0x35,
    S32 = 0x36, S64 = 0x37, S8 = 0x3C, S16 = 0x3D, S32_64 = 0x3E };

static inline uint64_t addr_of(const void* p) { return static_cast<uint64_t>(reinterpret_cast<uintptr_t>(p)); }

struct Gen {
    std::vector<uint8_t> c;
    uint32_t el = 1, sp = 1, i = 0;   // i = index of the instruction being translated
    void op(uint8_t o) { c.push_back(o); }
    void uleb(uint64_t v) { do { uint8_t b = v & 0x7F; v >>= 7; c.push_back(v ? b | 0x80 : b); } while (v); }
    void sleb(int64_t v) { for (;;) { uint8_t b = v & 0x7F; v >>= 7;
        if ((v == 0 && !(b & 0x40)) || (v == -1 && (b & 0x40))) { c.push_back(b); return; } c.push_back(b | 0x80); } }
    void k(uint64_t v) { op(0x42); sleb(static_cast<int64_t>(v)); }
    void k32(uint32_t v) { op(0x41); sleb(static_cast<int32_t>(v)); }
    void kp(uint64_t v) { if (ptr64) k(v); else k32(static_cast<uint32_t>(v)); }
    void get(uint8_t l) { op(0x20); uleb(l); }
    void set(uint8_t l) { op(0x21); uleb(l); }
    void mem(uint8_t o, uint64_t off) { op(o); uleb(0); uleb(off); }          // address already on the stack
    void load(uint8_t o, const void* p) { kp(0); mem(o, addr_of(p)); }        // from a fixed address
    void if_() { op(0x04); op(0x40); }
    void else_() { op(0x05); }
    void end() { op(0x0B); }

    const void* spreg() const { return (el != 0 && sp) ? static_cast<const void*>(&sp_el1) : static_cast<const void*>(&sp_el0); }
    void reg(uint32_t n, bool sf, bool use_sp = false) {
        if (n == 31 && !use_sp) { k(0); return; }
        load(sf ? L64 : L32U, n == 31 ? spreg() : &regs[n]);
    }
    void put(uint32_t n, uint8_t l, bool sf, bool use_sp = false) {          // register n = local l
        if (n == 31 && !use_sp) return;
        kp(0); get(l); if (!sf) { k(M32); op(AND); }
        mem(S64, addr_of(n == 31 ? spreg() : &regs[n]));
    }
    void pc_plus(int64_t off) { get(PCL); k(static_cast<uint64_t>(off)); op(ADD); }
    void leave(uint32_t count) { get(DONE); k32(count); op(ADD32); op(0x0F); }
    void exit_at(int64_t off, uint32_t count) { kp(0); pc_plus(off); mem(S64, addr_of(&pc)); leave(count); }

    void flag_const(uint32_t* f, uint32_t v) { kp(0); k32(v); mem(S32, addr_of(f)); }
    void nz_of_R(bool sf) {
        kp(0); get(R); k(sf ? 63 : 31); op(SHRU); op(WRAP); k32(1); op(AND32); mem(S32, addr_of(&fn));
        kp(0); get(R); if (!sf) { k(M32); op(AND); } op(EQZ); mem(S32, addr_of(&fz));
    }
    // Branch to pc+off. A branch back to the block's own start stays inside the compiled code for a while,
    // so interrupts and the timer are still looked at regularly. depth = number of ifs around this point.
    void branch(int64_t off, uint32_t count, uint32_t depth) {
        if (off == 0) {
            get(DONE); k32(count); op(ADD32); set(DONE);
            get(DONE); k32(LOOP_LIMIT); op(0x49 /* i32.lt_u */); op(0x0D /* br_if */); uleb(depth);
            exit_at(0, 0);
        } else exit_at(off, count);
    }
    // R = A + B, or A - B. A and B are full 64-bit locals; for 32-bit ops the flags use them shifted up.
    void addsub(bool sub, bool setf, bool sf) {
        if (!sf) { get(A); k(32); op(SHL); set(A); get(B); k(32); op(SHL); set(B); }
        get(A); get(B); op(sub ? SUB : ADD); set(R);
        if (setf) {
            kp(0); get(R); k(63); op(SHRU); op(WRAP); mem(S32, addr_of(&fn));
            kp(0); get(R); op(EQZ); mem(S32, addr_of(&fz));
            kp(0); if (sub) { get(A); get(B); op(GEU); } else { get(R); get(A); op(LTU); } mem(S32, addr_of(&fc));
            kp(0); get(A); get(B); op(XOR); if (!sub) { k(M64); op(XOR); }
            get(A); get(R); op(XOR); op(AND); k(63); op(SHRU); op(WRAP); mem(S32, addr_of(&fv));
        }
        if (!sf) { get(R); k(32); op(SHRU); set(R); }
    }
    void cond(uint32_t cc) {   // leaves an i32 0/1
        if (cc >= 14) { k32(1); return; }
        switch (cc >> 1) {
            case 0: load(L32, &fz); break;
            case 1: load(L32, &fc); break;
            case 2: load(L32, &fn); break;
            case 3: load(L32, &fv); break;
            case 4: load(L32, &fc); load(L32, &fz); op(EQZ32); op(AND32); break;
            case 5: load(L32, &fn); load(L32, &fv); op(EQ32); break;
            default: load(L32, &fn); load(L32, &fv); op(EQ32); load(L32, &fz); op(EQZ32); op(AND32); break;
        }
        if (cc & 1) op(EQZ32);
    }
    void shifted(uint32_t rm, uint32_t type, uint32_t amt, bool sf) {   // pushes the shifted register
        if (type == 3 && !sf) { reg(rm, false); op(WRAP); k32(amt); op(ROTR32); op(EXTU); return; }
        reg(rm, sf);
        if (!amt) return;
        if (type == 2 && !sf) op(EXT32);
        k(amt); op(type == 0 ? SHL : type == 1 ? SHRU : type == 2 ? SHRS : ROTR);
        if (!sf && type != 1) { k(M32); op(AND); }
    }
    void extended(uint32_t rm, uint32_t opt, uint32_t amt) {
        reg(rm, true);
        switch (opt) {
            case 0: k(0xFF); op(AND); break;   case 1: k(0xFFFF); op(AND); break;
            case 2: k(M32); op(AND); break;    case 4: op(EXT8); break;
            case 5: op(EXT16); break;          case 6: op(EXT32); break;
            default: break;
        }
        if (amt) { k(amt); op(SHL); }
    }
    // Check that [VA, VA+nb) is a TLB hit on RAM; otherwise stop before this instruction. HP = host address.
    void host(uint32_t nb, bool write) {
        uint32_t ok = 0;
        for (uint8_t ap = 0; ap < 4; ++ap) if (check_perm(ap, 0, 0, el, false, write)) ok |= 1u << ap;
        const uint64_t T = addr_of(&tlb[0]);
        get(VA); k(12); op(SHRU); k(TLB_SIZE - 1); op(AND); k(sizeof(TlbEntry)); op(MUL); if (!ptr64) op(WRAP); set(EP);
        get(EP); mem(L64, T + offsetof(TlbEntry, page)); get(VA); k(12); op(SHRU); op(EQ);
        get(EP); mem(L64, T + offsetof(TlbEntry, gen)); load(L64, &tlb_gen); op(EQ); op(AND32);
        k32(ok); get(EP); mem(0x2D /* i32.load8_u */, T + offsetof(TlbEntry, ap)); op(SHRU32); k32(1); op(AND32); op(AND32);
        get(VA); k(0xFFF); op(AND); k(4096 - nb + 1); op(LTU); op(AND32);
        // offset into RAM (wraps to a huge value below RAM_BASE)
        get(EP); mem(L64, T + offsetof(TlbEntry, pa_base)); get(VA); k(0xFFF); op(AND); op(OR); k(RAM_BASE); op(SUB); set(R);
        get(R); k(ram_end - RAM_BASE - nb + 1); op(LTU); op(AND32);
        op(EQZ32); if_(); exit_at(4LL * i, i); end();
        kp(addr_of(ram.data())); get(R); if (!ptr64) op(WRAP); op(ptr64 ? ADD : ADD32); set(HP);
    }

    // 1 = translated, continue; 2 = translated and the block ends; 0 = not supported.
    int insn(uint32_t w) {
        const uint32_t rd = w & 31, rn = (w >> 5) & 31, rm = (w >> 16) & 31;
        const bool sf = w >> 31;
        const int64_t here = 4LL * i;
        const uint32_t next = i + 1;
        if (w == 0xD503201FU || w == 0xD503233FU || w == 0xD50323BFU || w == 0xD503241FU ||
            w == 0xD503245FU || w == 0xD503249FU || w == 0xD50324DFU) return 1;
        // ---- branches ----
        if ((w & 0x7C000000U) == 0x14000000U) {
            if (w >> 31) { kp(0); pc_plus(here + 4); mem(S64, addr_of(&regs[30])); }
            branch(here + (sext(w & 0x3FFFFFFU, 26) * 4), next, 0); return 2;
        }
        if ((w & 0xFF000010U) == 0x54000000U) {            // taken leaves; not taken falls through
            cond(w & 15); if_(); branch(here + sext((w >> 5) & 0x7FFFFU, 19) * 4, next, 1); end(); return 1;
        }
        if ((w & 0x7E000000U) == 0x34000000U) {
            reg(rd, sf); op(EQZ); if ((w >> 24) & 1) op(EQZ32);
            if_(); branch(here + sext((w >> 5) & 0x7FFFFU, 19) * 4, next, 1); end(); return 1;
        }
        if ((w & 0x7E000000U) == 0x36000000U) {
            uint32_t bit = ((w >> 31) << 5) | ((w >> 19) & 31);
            reg(rd, true); k(bit); op(SHRU); k(1); op(AND); op(EQZ); if ((w >> 24) & 1) op(EQZ32);
            if_(); branch(here + sext((w >> 5) & 0x3FFFU, 14) * 4, next, 1); end(); return 1;
        }
        if ((w & 0xFFFFFC1FU) == 0xD61F0000U || (w & 0xFFFFFC1FU) == 0xD63F0000U || (w & 0xFFFFFC1FU) == 0xD65F0000U) {
            reg(rn, true); set(A);
            if ((w & 0xFFFFFC1FU) == 0xD63F0000U) { kp(0); pc_plus(here + 4); mem(S64, addr_of(&regs[30])); }
            kp(0); get(A); mem(S64, addr_of(&pc)); leave(next); return 2;
        }
        // ---- data processing, immediate ----
        if ((w & 0x1F800000U) == 0x11000000U) {
            bool sub = (w >> 30) & 1, s = (w >> 29) & 1;
            uint64_t imm = static_cast<uint64_t>((w >> 10) & 0xFFF) << (((w >> 22) & 1) * 12);
            reg(rn, sf, true); set(A); k(imm); set(B); addsub(sub, s, sf); put(rd, R, sf, !s); return 1;
        }
        if ((w & 0x1F800000U) == 0x12000000U) {
            uint32_t opc = (w >> 29) & 3, N = (w >> 22) & 1, immr = (w >> 16) & 63, imms = (w >> 10) & 63;
            if (!sf && N) return 0;
            uint32_t pattern = (N << 6) | (~imms & 63);
            if (pattern < 2 || (imms & ((1u << (31 - __builtin_clz(pattern))) - 1)) == ((1u << (31 - __builtin_clz(pattern))) - 1)) return 0;
            uint64_t wm = 0, tm = 0; decode_bit_masks(N, imms, immr, sf ? 64 : 32, wm, tm);
            reg(rn, sf); k(wm); op(opc == 1 ? OR : opc == 2 ? XOR : AND); set(R);
            if (opc == 3) { nz_of_R(sf); flag_const(&fc, 0); flag_const(&fv, 0); }
            put(rd, R, sf, opc != 3); return 1;
        }
        if ((w & 0x1F800000U) == 0x12800000U) {
            uint32_t opc = (w >> 29) & 3, sh = ((w >> 21) & 3) * 16;
            if (opc == 1 || (!sf && sh >= 32)) return 0;
            uint64_t imm = static_cast<uint64_t>((w >> 5) & 0xFFFF) << sh;
            if (opc == 3) { reg(rd, sf); k(~(0xFFFFULL << sh)); op(AND); k(imm); op(OR); }
            else k(opc == 0 ? ~imm : imm);
            set(R); put(rd, R, sf); return 1;
        }
        if ((w & 0x1F000000U) == 0x10000000U) {
            int64_t imm = sext((((w >> 5) & 0x7FFFFU) << 2) | ((w >> 29) & 3U), 21);
            if (w >> 31) { pc_plus(here); k(~0xFFFULL); op(AND); k(static_cast<uint64_t>(imm * 4096)); op(ADD); }
            else pc_plus(here + imm);
            set(R); put(rd, R, true); return 1;
        }
        if ((w & 0x1F800000U) == 0x13000000U) {
            uint32_t opc = (w >> 29) & 3, N = (w >> 22) & 1, immr = (w >> 16) & 63, imms = (w >> 10) & 63;
            if (opc == 3 || N != (uint32_t)sf || (!sf && (immr > 31 || imms > 31))) return 0;
            uint64_t wm = 0, tm = 0; decode_bit_masks(N, imms, immr, sf ? 64 : 32, wm, tm);
            reg(rn, sf); set(A);
            if (sf || !immr) { get(A); if (immr) { k(immr); op(ROTR); } }
            else { get(A); op(WRAP); k32(immr); op(ROTR32); op(EXTU); }
            k(wm); op(AND);                                    // rotated & wmask
            if (opc == 1) { reg(rd, sf); k(~wm); op(AND); op(OR); }
            k(tm); op(AND);
            if (opc == 0) { k(0); get(A); k(imms); op(SHRU); k(1); op(AND); op(SUB); k(~tm); op(AND); op(OR); }
            else if (opc == 1) { reg(rd, sf); k(~tm); op(AND); op(OR); }
            set(R); put(rd, R, sf); return 1;
        }
        if ((w & 0x7FA00000U) == 0x13800000U) {
            uint32_t lsb = (w >> 10) & 63, size = sf ? 64 : 32;
            if (((w >> 22) & 1) != (uint32_t)sf || lsb >= size) return 0;
            reg(rm, sf); if (lsb) { k(lsb); op(SHRU); reg(rn, sf); k(size - lsb); op(SHL); op(OR); }
            set(R); put(rd, R, sf); return 1;
        }
        // ---- data processing, register ----
        if ((w & 0x1F000000U) == 0x0A000000U) {
            uint32_t opc = (w >> 29) & 3, type = (w >> 22) & 3, amt = (w >> 10) & 63;
            if (!sf && amt > 31) return 0;
            reg(rn, sf); shifted(rm, type, amt, sf);
            if ((w >> 21) & 1) { k(sf ? M64 : M32); op(XOR); }
            op(opc == 1 ? OR : opc == 2 ? XOR : AND); set(R);
            if (opc == 3) { nz_of_R(sf); flag_const(&fc, 0); flag_const(&fv, 0); }
            put(rd, R, sf); return 1;
        }
        if ((w & 0x1F200000U) == 0x0B000000U) {
            uint32_t type = (w >> 22) & 3, amt = (w >> 10) & 63;
            if (type == 3 || (!sf && amt > 31)) return 0;
            bool sub = (w >> 30) & 1, s = (w >> 29) & 1;
            reg(rn, sf); set(A); shifted(rm, type, amt, sf); set(B); addsub(sub, s, sf); put(rd, R, sf); return 1;
        }
        if ((w & 0x1FE00000U) == 0x0B200000U) {
            uint32_t opt = (w >> 13) & 7, amt = (w >> 10) & 7;
            if (amt > 4) return 0;
            bool sub = (w >> 30) & 1, s = (w >> 29) & 1;
            reg(rn, sf, true); set(A); extended(rm, opt, amt); if (!sf) { k(M32); op(AND); } set(B);
            addsub(sub, s, sf); put(rd, R, sf, !s); return 1;
        }
        if ((w & 0x3FE00800U) == 0x1A800000U) {
            bool inv = (w >> 30) & 1, inc = (w >> 10) & 1;
            reg(rn, sf); reg(rm, sf); if (inv) { k(M64); op(XOR); } if (inc) { k(1); op(ADD); }
            cond((w >> 12) & 15); op(0x1B /* select */); set(R); put(rd, R, sf); return 1;
        }
        if ((w & 0x3FE00410U) == 0x3A400000U) {            // CCMN / CCMP
            bool sub = (w >> 30) & 1;
            cond((w >> 12) & 15); if_();
            reg(rn, sf); set(A); if ((w >> 11) & 1) k(rm); else reg(rm, sf); set(B); addsub(sub, true, sf);
            else_();
            flag_const(&fn, (w >> 3) & 1); flag_const(&fz, (w >> 2) & 1); flag_const(&fc, (w >> 1) & 1); flag_const(&fv, w & 1);
            end(); return 1;
        }
        if ((w & 0x7F000000U) == 0x1B000000U) {
            uint32_t op31 = (w >> 21) & 7, o0 = (w >> 15) & 1, ra = (w >> 10) & 31;
            bool wide = op31 == 1 || op31 == 5;
            if (!(op31 == 0 || (wide && sf))) return 0;
            reg(ra, sf);
            if (wide) { reg(rn, false); if (op31 == 1) op(EXT32); reg(rm, false); if (op31 == 1) op(EXT32); }
            else { reg(rn, sf); reg(rm, sf); }
            op(MUL); op(o0 ? SUB : ADD); set(R); put(rd, R, sf); return 1;
        }
        if ((w & 0x7FE00000U) == 0x1AC00000U) {
            uint32_t o = (w >> 10) & 63;
            if (o < 8 || o > 11) return 0;
            if (o == 11 && !sf) { reg(rn, false); op(WRAP); reg(rm, false); op(WRAP); op(ROTR32); op(EXTU); }
            else {
                reg(rn, sf); if (o == 10 && !sf) op(EXT32);
                reg(rm, sf); k(sf ? 63 : 31); op(AND);
                op(o == 8 ? SHL : o == 9 ? SHRU : o == 10 ? SHRS : ROTR);
            }
            set(R); put(rd, R, sf); return 1;
        }
        // ---- loads and stores (integer only) ----
        if ((w & 0x3E000000U) == 0x28000000U) {            // pairs
            uint32_t opc = w >> 30, mode = (w >> 23) & 3, L = (w >> 22) & 1, rt = rd, rt2 = (w >> 10) & 31;
            if (opc == 3 || (opc == 1 && !L)) return 0;
            uint32_t sz = opc == 2 ? 8 : 4;
            int64_t imm = sext((w >> 15) & 0x7F, 7) * sz;
            bool wb = mode & 1;
            if ((wb && rn != 31 && (rn == rt || rn == rt2)) || (L && rt == rt2)) return 0;
            reg(rn, true, true); if (mode != 1 && imm) { k(imm); op(ADD); } set(VA);
            host(sz * 2, !L);
            if (L) {
                uint8_t lo = sz == 8 ? L64 : opc == 1 ? L32S : L32U;
                get(HP); mem(lo, 0); set(A); get(HP); mem(lo, sz); set(B);
                put(rt, A, true); put(rt2, B, true);
            } else {
                get(HP); reg(rt, sz == 8); mem(sz == 8 ? S64 : S32_64, 0);
                get(HP); reg(rt2, sz == 8); mem(sz == 8 ? S64 : S32_64, sz);
            }
            if (wb) { get(VA); if (mode == 1) { k(imm); op(ADD); } set(R); put(rn, R, true, true); }
            return 1;
        }
        if ((w & 0x3E000000U) == 0x38000000U) {
            uint32_t sz = w >> 30, opc = (w >> 22) & 3, nb = 1u << sz, rt = rd;
            if ((sz == 3 && opc >= 2) || (sz == 2 && opc == 3)) return 0;
            bool post = false, wb = false;
            int64_t imm = 0;
            if ((w >> 24) & 1) { reg(rn, true, true); imm = static_cast<int64_t>((w >> 10) & 0xFFF) * nb; if (imm) { k(imm); op(ADD); } }
            else if (!((w >> 21) & 1)) {
                uint32_t t = (w >> 10) & 3;
                if (t == 2) return 0;
                imm = sext((w >> 12) & 0x1FF, 9); post = t == 1; wb = t == 1 || t == 3;
                if (wb && rn != 31 && rn == rt) return 0;
                reg(rn, true, true); if (!post && imm) { k(imm); op(ADD); }
            } else {
                uint32_t opt = (w >> 13) & 7;
                if (((w >> 10) & 3) != 2 || !(opt == 2 || opt == 3 || opt == 6 || opt == 7)) return 0;
                reg(rn, true, true); extended(rm, opt, ((w >> 12) & 1) ? sz : 0); op(ADD);
            }
            set(VA);
            host(nb, opc == 0);
            static const uint8_t LU[4] = {L8U, L16U, L32U, L64}, LS[4] = {L8S, L16S, L32S, L64}, ST[4] = {S8, S16, S32_64, S64};
            if (opc == 0) { get(HP); reg(rt, true); mem(ST[sz], 0); }
            else {
                get(HP); mem(opc == 1 ? LU[sz] : LS[sz], 0); set(A);
                put(rt, A, opc != 3);
            }
            if (wb) { get(VA); if (post) { k(imm); op(ADD); } set(R); put(rn, R, true, true); }
            return 1;
        }
        return 0;
    }
};

// Translate up to MAX_N instructions at `code` (which may not run past its page). Returns how many.
static uint32_t translate_block(const uint8_t* code, uint32_t room, uint32_t el, uint32_t spsel_v, std::vector<uint8_t>& out) {
    Gen g; g.el = el; g.sp = spsel_v;
    g.load(L64, &pc); g.set(PCL);
    g.op(0x03); g.op(0x40);                   // loop
    uint32_t n = 0; int r = 1;
    while (n < room && n < MAX_N && r == 1) {
        uint32_t w; std::memcpy(&w, code + 4 * n, 4);
        g.i = n;
        size_t mark = g.c.size();
        r = g.insn(w);
        if (r) ++n; else g.c.resize(mark);
    }
    if (!n) return 0;
    if (r != 2) g.exit_at(4LL * n, n);
    g.op(0x0B); g.k32(0); g.op(0x0B);          // end loop; (never reached) result; end of function

    Gen m;
    const uint8_t head[] = {0, 'a', 's', 'm', 1, 0, 0, 0,
        1, 5, 1, 0x60, 0, 1, 0x7F,             // type () -> i32
        2, 8, 1, 1, 'e', 1, 'm', 2, static_cast<uint8_t>(ptr64 ? 4 : 0), 0,   // import memory e.m
        3, 2, 1, 0,                            // one function
        7, 5, 1, 1, 'f', 0, 0};                // export it as f
    m.c.assign(head, head + sizeof head);
    Gen b;                                     // function body
    const uint8_t pt = ptr64 ? 0x7E : 0x7F;
    b.c = {3, 5, 0x7E, 2, pt, 1, 0x7F};        // locals: 5 x i64, 2 x pointer, 1 x i32
    b.c.insert(b.c.end(), g.c.begin(), g.c.end());
    Gen s; s.uleb(1); s.uleb(b.c.size()); s.c.insert(s.c.end(), b.c.begin(), b.c.end());
    m.op(10); m.uleb(s.c.size()); m.c.insert(m.c.end(), s.c.begin(), s.c.end());
    out.swap(m.c);
    return n;
}

// Run compiled code at the current PC. Returns instructions executed; 0 means "interpret one".
static inline uint32_t run() {
    if (!mmu_on || (pc & 3)) return 0;
    if (!(daif & 0x80ULL) && sr_vals[SR(3,0,12,0,0)] != 0 && (timer_irq_pending() || uart_irq_pending() || vgpu::irq_pending())) return 0;
    if (((pc & ~0xFFCULL) | (uint64_t(cur_el) << 2)) != fetch_key || fetch_gen != tlb_gen) {
        try { fetch_insn(pc); } catch (...) { return 0; }      // the interpreter raises the fault
        if (((pc & ~0xFFCULL) | (uint64_t(cur_el) << 2)) != fetch_key) return 0;
    }
    const uint8_t* code = fetch_host + (pc & 0xFFF);
    const uint64_t key = (static_cast<uint64_t>(code - ram.data()) << 2) | (cur_el ? 2 : 0) | (spsel & 1);
    if (cache.empty()) cache.assign(CACHE, Entry{M64, 0, 0, 0, {}});
    Entry& e = cache[((key >> 4) ^ (key >> 18) ^ key) & (CACHE - 1)];
    if (e.key != key || (e.n && std::memcmp(e.words, code, e.n * 4) != 0)) {
        if (e.fn > 0) { free_slots.push_back(e.fn); --live; }
        e = Entry{key, 0, 0, 0, {}};
    }
    if (e.fn == 0) {
        if (++e.hits < HOT) return 0;
        if (live >= MAX_SLOTS) { flush(); return 0; }
        std::vector<uint8_t> bytes;
        const uint32_t n = translate_block(code, (0x1000 - (pc & 0xFFF)) / 4, cur_el, spsel, bytes);
        if (!n) { e.fn = -1; e.n = 1; std::memcpy(e.words, code, 4); return 0; }
        int slot = 0;
        if (!free_slots.empty()) { slot = free_slots.back(); free_slots.pop_back(); }
        const int idx = aeot_jit_compile(static_cast<double>(addr_of(bytes.data())), static_cast<int>(bytes.size()), slot);
        if (idx < 0) { on = false; return 0; }
        e.fn = idx; e.n = n; std::memcpy(e.words, code, n * 4);
        ++compiled; ++live;
    }
    if (e.fn < 0) return 0;
    const uint32_t done = reinterpret_cast<uint32_t (*)()>(static_cast<uintptr_t>(e.fn))();
    steps += done; insns += done; ++runs;
    return done;
}
} // namespace jit
