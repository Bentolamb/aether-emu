// Experimental decoded-block cache. Off unless aeot_dec_set(1).
//
// The interpreter decodes every instruction each time it runs. Here a straight run of common integer
// instructions is decoded once into Op records and then executed by one switch. Ideas (decode once, side
// exits, self-loops, one interrupt check per block) follow unkernel's kwemu by Pooya Parsa
// (https://github.com/Aditya1404Sal/unkernel, used by wasmdroid); the code is original.
//
// Same safety rules as jit.h: a load/store that is not a plain TLB hit on RAM ends the block *before*
// that instruction, so faults and MMIO always happen in the interpreter; the guest code bytes are
// re-checked on every entry; only used while the MMU is on.
namespace dec {

static constexpr uint32_t MAX_N = 64, BLOCKS = 1u << 15, OPS = 1u << 19, LOOP_LIMIT = 2000;
static bool on = false;
static uint64_t insns = 0;

enum Kind : uint8_t { NOP, ADDI, ADDSI, LOGI, MOVI, MOVK, PCREL, PAGE, BFM, EXTR, LOGR, ADDR, ADDSR, ADDX, CSEL,
                      CCMP, MADD, SHV, B, BCOND, CBZ, TBZ, BR, LDR, STR, LDP, STP };
enum : uint8_t { ZR = 31, SP = 32 };
struct Op {
    Kind k; uint8_t rd, rn, rm;
    uint8_t sf, a, b, c;       // meaning depends on k
    uint64_t imm, imm2;
};
struct Block { uint64_t key; uint32_t first, n; };
static std::vector<Block> blocks;
static std::vector<Op> ops;
static std::vector<uint32_t> words;
static uint32_t used = 0;

static void flush() { for (auto& b : blocks) b = Block{M64, 0, 0}; used = 0; }

// Returns false when the instruction is left to the interpreter.
static bool decode(uint32_t w, Op& o) {
    const uint8_t rd = w & 31, rn = (w >> 5) & 31, rm = (w >> 16) & 31;
    const bool sf = w >> 31;
    o = Op{NOP, rd, rn, rm, sf, 0, 0, 0, 0, 0};
    if (w == 0xD503201FU || w == 0xD503233FU || w == 0xD50323BFU || w == 0xD503241FU ||
        w == 0xD503245FU || w == 0xD503249FU || w == 0xD50324DFU) return true;
    if ((w & 0x7C000000U) == 0x14000000U) { o.k = B; o.a = sf; o.imm = sext(w & 0x3FFFFFFU, 26) * 4; return true; }
    if ((w & 0xFF000010U) == 0x54000000U) { o.k = BCOND; o.a = w & 15; o.imm = sext((w >> 5) & 0x7FFFFU, 19) * 4; return true; }
    if ((w & 0x7E000000U) == 0x34000000U) { o.k = CBZ; o.a = (w >> 24) & 1; o.imm = sext((w >> 5) & 0x7FFFFU, 19) * 4; return true; }
    if ((w & 0x7E000000U) == 0x36000000U) {
        o.k = TBZ; o.a = (w >> 24) & 1; o.b = ((w >> 31) << 5) | ((w >> 19) & 31); o.imm = sext((w >> 5) & 0x3FFFU, 14) * 4; return true;
    }
    if ((w & 0xFFFFFC1FU) == 0xD61F0000U || (w & 0xFFFFFC1FU) == 0xD63F0000U || (w & 0xFFFFFC1FU) == 0xD65F0000U) {
        o.k = BR; o.a = (w & 0xFFFFFC1FU) == 0xD63F0000U; return true;
    }
    if ((w & 0x1F800000U) == 0x11000000U) {
        o.a = (w >> 30) & 1; o.k = (w >> 29) & 1 ? ADDSI : ADDI;
        o.imm = static_cast<uint64_t>((w >> 10) & 0xFFF) << (((w >> 22) & 1) * 12);
        if (rn == 31) o.rn = SP;
        if (o.k == ADDI && rd == 31) o.rd = SP;
        return true;
    }
    if ((w & 0x1F800000U) == 0x12000000U) {
        uint32_t opc = (w >> 29) & 3, N = (w >> 22) & 1, immr = (w >> 16) & 63, imms = (w >> 10) & 63;
        if (!sf && N) return false;
        uint32_t pattern = (N << 6) | (~imms & 63);
        if (pattern < 2) return false;
        uint32_t levels = (1u << (31 - __builtin_clz(pattern))) - 1;
        if ((imms & levels) == levels) return false;
        uint64_t wm = 0, tm = 0; decode_bit_masks(N, imms, immr, sf ? 64 : 32, wm, tm);
        o.k = LOGI; o.a = opc; o.imm = wm;
        if (rd == 31 && opc != 3) o.rd = SP;
        return true;
    }
    if ((w & 0x1F800000U) == 0x12800000U) {
        uint32_t opc = (w >> 29) & 3, sh = ((w >> 21) & 3) * 16;
        if (opc == 1 || (!sf && sh >= 32)) return false;
        uint64_t imm = static_cast<uint64_t>((w >> 5) & 0xFFFF) << sh;
        if (opc == 3) { o.k = MOVK; o.imm = imm; o.imm2 = ~(0xFFFFULL << sh); }
        else { o.k = MOVI; o.imm = opc == 0 ? ~imm : imm; }
        return true;
    }
    if ((w & 0x1F000000U) == 0x10000000U) {
        int64_t imm = sext((((w >> 5) & 0x7FFFFU) << 2) | ((w >> 29) & 3U), 21);
        o.sf = 1; o.k = sf ? PAGE : PCREL; o.imm = sf ? imm * 4096 : imm; return true;
    }
    if ((w & 0x1F800000U) == 0x13000000U) {
        uint32_t opc = (w >> 29) & 3, N = (w >> 22) & 1, immr = (w >> 16) & 63, imms = (w >> 10) & 63;
        if (opc == 3 || N != (uint32_t)sf || (!sf && (immr > 31 || imms > 31))) return false;
        uint64_t wm = 0, tm = 0; decode_bit_masks(N, imms, immr, sf ? 64 : 32, wm, tm);
        o.k = BFM; o.a = opc; o.b = immr; o.c = imms; o.imm = wm; o.imm2 = tm; return true;
    }
    if ((w & 0x7FA00000U) == 0x13800000U) {
        uint32_t lsb = (w >> 10) & 63;
        if (((w >> 22) & 1) != (uint32_t)sf || lsb >= (sf ? 64u : 32u)) return false;
        o.k = EXTR; o.a = lsb; return true;
    }
    if ((w & 0x1F000000U) == 0x0A000000U) {
        uint32_t amt = (w >> 10) & 63;
        if (!sf && amt > 31) return false;
        o.k = LOGR; o.a = (w >> 29) & 3; o.b = (w >> 22) & 3; o.c = amt; o.imm = (w >> 21) & 1 ? M64 : 0; return true;
    }
    if ((w & 0x1F200000U) == 0x0B000000U) {
        uint32_t type = (w >> 22) & 3, amt = (w >> 10) & 63;
        if (type == 3 || (!sf && amt > 31)) return false;
        o.k = (w >> 29) & 1 ? ADDSR : ADDR; o.a = (w >> 30) & 1; o.b = type; o.c = amt; return true;
    }
    if ((w & 0x1FE00000U) == 0x0B200000U) {
        uint32_t amt = (w >> 10) & 7;
        if (amt > 4) return false;
        o.k = ADDX; o.a = (w >> 30) & 1; o.b = (w >> 13) & 7; o.c = amt; o.imm = (w >> 29) & 1;
        if (rn == 31) o.rn = SP;
        if (rd == 31 && !o.imm) o.rd = SP;
        return true;
    }
    if ((w & 0x3FE00800U) == 0x1A800000U) { o.k = CSEL; o.a = (w >> 12) & 15; o.b = (w >> 30) & 1; o.c = (w >> 10) & 1; return true; }
    if ((w & 0x3FE00410U) == 0x3A400000U) {
        o.k = CCMP; o.a = (w >> 12) & 15; o.b = (w >> 30) & 1; o.c = (w >> 11) & 1; o.imm = w & 15; return true;
    }
    if ((w & 0x7F000000U) == 0x1B000000U) {
        uint32_t op31 = (w >> 21) & 7;
        bool wide = op31 == 1 || op31 == 5;
        if (!(op31 == 0 || (wide && sf))) return false;
        o.k = MADD; o.a = (w >> 10) & 31; o.b = (w >> 15) & 1; o.c = op31; return true;
    }
    if ((w & 0x7FE00000U) == 0x1AC00000U) {
        uint32_t s = (w >> 10) & 63;
        if (s < 8 || s > 11) return false;
        o.k = SHV; o.a = s - 8; return true;
    }
    if ((w & 0x3E000000U) == 0x28000000U) {                 // pairs: a=rt2, b=size, c=mode, imm=offset
        uint32_t opc = w >> 30, mode = (w >> 23) & 3, L = (w >> 22) & 1, rt = rd, rt2 = (w >> 10) & 31;
        if (opc == 3 || (opc == 1 && !L)) return false;
        uint32_t sz = opc == 2 ? 8 : 4;
        bool wb = mode & 1;
        if ((wb && rn != 31 && (rn == rt || rn == rt2)) || (L && rt == rt2)) return false;
        o.k = L ? LDP : STP; o.a = rt2; o.b = sz; o.c = mode; o.sf = opc == 1;
        o.imm = sext((w >> 15) & 0x7F, 7) * static_cast<int64_t>(sz);
        if (rn == 31) o.rn = SP;
        return true;
    }
    if ((w & 0x3E000000U) == 0x38000000U) {                 // a=size log2, b=addressing, c=opc
        uint32_t sz = w >> 30, opc = (w >> 22) & 3, rt = rd;
        if ((sz == 3 && opc >= 2) || (sz == 2 && opc == 3)) return false;
        o.k = opc == 0 ? STR : LDR; o.a = sz; o.c = opc;
        if ((w >> 24) & 1) { o.b = 0; o.imm = static_cast<uint64_t>((w >> 10) & 0xFFF) << sz; }
        else if (!((w >> 21) & 1)) {
            uint32_t t = (w >> 10) & 3;
            if (t == 2) return false;
            o.imm = sext((w >> 12) & 0x1FF, 9); o.b = t;          // 0 offset, 1 post, 3 pre
            if (t && rn != 31 && rn == rt) return false;
        } else {
            uint32_t opt = (w >> 13) & 7;
            if (((w >> 10) & 3) != 2 || !(opt == 2 || opt == 3 || opt == 6 || opt == 7)) return false;
            o.b = 4; o.imm = opt; o.imm2 = ((w >> 12) & 1) ? sz : 0;
        }
        if (rn == 31) o.rn = SP;
        return true;
    }
    return false;
}

static inline uint64_t& spr() { return (cur_el != 0 && spsel) ? sp_el1 : sp_el0; }
static inline uint64_t rr(uint8_t n) { return n < 31 ? regs[n] : n == ZR ? 0 : spr(); }
static inline void wr(uint8_t n, uint64_t v, bool sf) {
    if (!sf) v &= M32;
    if (n < 31) regs[n] = v; else if (n == SP) spr() = v;
}
static inline uint64_t addsub(uint64_t x, uint64_t y, bool sub, bool setf, bool sf) {
    if (!sf) { x <<= 32; y <<= 32; }
    const uint64_t r = sub ? x - y : x + y;
    if (setf) {
        fn = r >> 63; fz = r == 0;
        fc = sub ? x >= y : r < x;
        fv = (((sub ? x ^ y : ~(x ^ y)) & (x ^ r)) >> 63);
    }
    return sf ? r : r >> 32;
}
static inline void nz(uint64_t r, bool sf) { if (!sf) r <<= 32; fn = r >> 63; fz = r == 0; fc = 0; fv = 0; }
static inline bool cond(uint32_t cc) {
    bool r;
    switch (cc >> 1) {
        case 0: r = fz; break; case 1: r = fc; break; case 2: r = fn; break; case 3: r = fv; break;
        case 4: r = fc && !fz; break; case 5: r = fn == fv; break; case 6: r = fn == fv && !fz; break;
        default: return true;
    }
    return (cc & 1) ? !r : r;
}
static inline uint64_t shifted(uint64_t v, uint32_t type, uint32_t amt, bool sf) {
    if (!sf) v &= M32;
    if (!amt) return v;
    switch (type) {
        case 0: v <<= amt; break;
        case 1: return v >> amt;
        case 2: v = sf ? static_cast<uint64_t>(static_cast<int64_t>(v) >> amt)
                       : static_cast<uint32_t>(static_cast<int32_t>(v) >> amt); break;
        default: v = sf ? (v >> amt) | (v << (64 - amt)) : (v >> amt) | (v << (32 - amt)); break;
    }
    return sf ? v : v & M32;
}
static inline uint64_t extended(uint64_t v, uint32_t opt, uint32_t amt) {
    switch (opt) {
        case 0: v &= 0xFF; break;   case 1: v &= 0xFFFF; break;   case 2: v &= M32; break;
        case 4: v = static_cast<uint64_t>(static_cast<int64_t>(static_cast<int8_t>(v))); break;
        case 5: v = static_cast<uint64_t>(static_cast<int64_t>(static_cast<int16_t>(v))); break;
        case 6: v = static_cast<uint64_t>(static_cast<int64_t>(static_cast<int32_t>(v))); break;
        default: break;
    }
    return v << amt;
}
// Host pointer for [va, va+nb) if it is a TLB hit on RAM that needs no fault handling, else null.
static inline uint8_t* host(uint64_t va, uint32_t nb, bool write) {
    const uint64_t page = va >> 12, off = va & 0xFFF;
    const TlbEntry& e = tlb[page & (TLB_SIZE - 1)];
    if (e.page != page || e.gen != tlb_gen || off + nb > 0x1000 || !check_perm(e.ap, 0, 0, cur_el, false, write)) return nullptr;
    const uint64_t at = (e.pa_base | off) - RAM_BASE;
    if (at > ram_end - RAM_BASE - nb) return nullptr;
    return ram.data() + at;
}
template <class T> static inline uint64_t rd_(const uint8_t* p) { T v; std::memcpy(&v, p, sizeof v); return static_cast<uint64_t>(v); }
static inline uint64_t load(const uint8_t* p, uint32_t sz, uint32_t opc) {
    if (opc == 1) switch (sz) { case 0: return *p; case 1: return rd_<uint16_t>(p); case 2: return rd_<uint32_t>(p); default: return rd_<uint64_t>(p); }
    int64_t v = sz == 0 ? static_cast<int8_t>(*p) : sz == 1 ? static_cast<int16_t>(rd_<uint16_t>(p)) : static_cast<int32_t>(rd_<uint32_t>(p));
    return static_cast<uint64_t>(v);
}
static inline void store(uint8_t* p, uint64_t v, uint32_t nb) {
    switch (nb) { case 1: *p = v; break; case 2: std::memcpy(p, &v, 2); break; case 4: std::memcpy(p, &v, 4); break; default: std::memcpy(p, &v, 8); }
}

// Execute one decoded block starting at pc. Returns the number of instructions completed.
static uint32_t exec(const Op* first, uint32_t n) {
    const uint64_t start = pc;
    uint32_t done = 0, i = 0;
#define LEAVE(target, count) do { pc = (target); return done + (count); } while (0)
#define JUMP(target) do { const uint64_t t_ = (target); done += i + 1; if (t_ == start && done < LOOP_LIMIT) goto again; pc = t_; return done; } while (0)
again:
    for (i = 0; i < n; ++i) {
        const Op& o = first[i];
        const bool sf = o.sf;
        switch (o.k) {
            case NOP: break;
            case ADDI: wr(o.rd, addsub(rr(o.rn), o.imm, o.a, false, sf), sf); break;
            case ADDSI: wr(o.rd, addsub(rr(o.rn), o.imm, o.a, true, sf), sf); break;
            case LOGI: {
                const uint64_t x = rr(o.rn), r = o.a == 1 ? x | o.imm : o.a == 2 ? x ^ o.imm : x & o.imm;
                if (o.a == 3) nz(r, sf);
                wr(o.rd, r, sf); break;
            }
            case MOVI: wr(o.rd, o.imm, sf); break;
            case MOVK: wr(o.rd, (rr(o.rd) & o.imm2) | o.imm, sf); break;
            case PCREL: wr(o.rd, start + 4ULL * i + o.imm, true); break;
            case PAGE: wr(o.rd, ((start + 4ULL * i) & ~0xFFFULL) + o.imm, true); break;
            case BFM: {
                const uint64_t x = sf ? rr(o.rn) : rr(o.rn) & M32, d = o.a == 1 ? rr(o.rd) : 0;
                const uint32_t r = o.b;
                const uint64_t rot = !r ? x : sf ? (x >> r) | (x << (64 - r)) : ((x >> r) | (x << (32 - r))) & M32;
                const uint64_t bot = (d & ~o.imm) | (rot & o.imm);
                const uint64_t top = o.a == 0 ? (0 - ((x >> o.c) & 1)) : d;
                wr(o.rd, (top & ~o.imm2) | (bot & o.imm2), sf); break;
            }
            case EXTR: {
                const uint64_t lo = sf ? rr(o.rm) : rr(o.rm) & M32;
                wr(o.rd, o.a ? (lo >> o.a) | (rr(o.rn) << ((sf ? 64 : 32) - o.a)) : lo, sf); break;
            }
            case LOGR: {
                const uint64_t x = rr(o.rn), y = shifted(rr(o.rm), o.b, o.c, sf) ^ o.imm;
                const uint64_t r = o.a == 1 ? x | y : o.a == 2 ? x ^ y : x & y;
                if (o.a == 3) nz(r, sf);
                wr(o.rd, r, sf); break;
            }
            case ADDR: wr(o.rd, addsub(rr(o.rn), shifted(rr(o.rm), o.b, o.c, sf), o.a, false, sf), sf); break;
            case ADDSR: wr(o.rd, addsub(rr(o.rn), shifted(rr(o.rm), o.b, o.c, sf), o.a, true, sf), sf); break;
            case ADDX: wr(o.rd, addsub(rr(o.rn), extended(rr(o.rm), o.b, o.c), o.a, o.imm, sf), sf); break;
            case CSEL: {
                uint64_t v;
                if (cond(o.a)) v = rr(o.rn);
                else { v = rr(o.rm); if (o.b) v = ~v; if (o.c) v += 1; }
                wr(o.rd, v, sf); break;
            }
            case CCMP:
                if (cond(o.a)) addsub(rr(o.rn), o.c ? o.rm : rr(o.rm), o.b, true, sf);
                else { fn = (o.imm >> 3) & 1; fz = (o.imm >> 2) & 1; fc = (o.imm >> 1) & 1; fv = o.imm & 1; }
                break;
            case MADD: {
                uint64_t x = rr(o.rn), y = rr(o.rm);
                if (o.c == 1) { x = static_cast<uint64_t>(static_cast<int64_t>(static_cast<int32_t>(x))); y = static_cast<uint64_t>(static_cast<int64_t>(static_cast<int32_t>(y))); }
                else if (o.c == 5) { x &= M32; y &= M32; }
                wr(o.rd, o.b ? rr(o.a) - x * y : rr(o.a) + x * y, sf); break;
            }
            case SHV: {
                const uint32_t amt = rr(o.rm) & (sf ? 63 : 31);
                wr(o.rd, shifted(rr(o.rn), o.a, amt, sf), sf); break;
            }
            case B:
                if (o.a) regs[30] = start + 4ULL * i + 4;
                JUMP(start + 4ULL * i + o.imm);
            case BCOND: if (cond(o.a)) JUMP(start + 4ULL * i + o.imm); break;
            case CBZ: {
                const uint64_t v = sf ? rr(o.rd) : rr(o.rd) & M32;
                if ((v != 0) == (o.a != 0)) JUMP(start + 4ULL * i + o.imm);
                break;
            }
            case TBZ: if (((rr(o.rd) >> o.b) & 1) == o.a) JUMP(start + 4ULL * i + o.imm); break;
            case BR: {
                const uint64_t t = rr(o.rn);
                if (o.a) regs[30] = start + 4ULL * i + 4;
                LEAVE(t, i + 1);
            }
            case LDR: case STR: {
                const uint64_t base = rr(o.rn);
                uint64_t va = base;
                if (o.b == 4) va += extended(rr(o.rm), static_cast<uint32_t>(o.imm), static_cast<uint32_t>(o.imm2));
                else if (o.b != 1) va += o.imm;
                uint8_t* p = host(va, 1u << o.a, o.k == STR);
                if (!p) LEAVE(start + 4ULL * i, i);
                if (o.k == STR) store(p, rr(o.rd), 1u << o.a);
                else wr(o.rd, load(p, o.a, o.c), o.c != 3);
                if (o.b == 1 || o.b == 3) wr(o.rn, o.b == 1 ? va + o.imm : va, true);
                break;
            }
            case LDP: case STP: {
                uint64_t va = rr(o.rn);
                if (o.c != 1) va += o.imm;
                uint8_t* p = host(va, o.b * 2u, o.k == STP);
                if (!p) LEAVE(start + 4ULL * i, i);
                if (o.k == STP) { store(p, rr(o.rd), o.b); store(p + o.b, rr(o.a), o.b); }
                else {
                    const uint32_t lg = o.b == 8 ? 3 : 2, how = sf ? 2 : 1;     // sf marks LDPSW
                    const uint64_t x = load(p, lg, how), y = load(p + o.b, lg, how);
                    wr(o.rd, x, true); wr(o.a, y, true);
                }
                if (o.c & 1) wr(o.rn, o.c == 1 ? va + o.imm : va, true);
                break;
            }
        }
    }
    pc = start + 4ULL * n;
    return done + n;
#undef LEAVE
#undef JUMP
}

// Decode up to MAX_N instructions at `code` (not past its page) into the cache slot.
static void build(Block& blk, uint64_t key, const uint8_t* code, uint32_t room) {
    if (used + MAX_N > OPS) flush();
    uint32_t n = 0;
    while (n < room && n < MAX_N) {
        uint32_t w; std::memcpy(&w, code + 4 * n, 4);
        words[used + n] = w;
        if (!decode(w, ops[used + n])) break;
        ++n;
        const Kind k = ops[used + n - 1].k;
        if (k == B || k == BR) break;
    }
    blk = Block{key, used, n};
    used += n ? n : 1;                        // n == 0 still keeps the word, to notice if the code changes
}

// Run cached code at the current PC. Returns instructions executed; 0 means "interpret one".
static inline uint32_t run() {
    if (!mmu_on || (pc & 3)) return 0;
    if (!(daif & 0x80ULL) && sr_vals[SR(3,0,12,0,0)] != 0 && (timer_irq_pending() || uart_irq_pending() || vgpu::irq_pending())) return 0;
    if (((pc & ~0xFFCULL) | (uint64_t(cur_el) << 2)) != fetch_key || fetch_gen != tlb_gen) {
        try { fetch_insn(pc); } catch (...) { return 0; }      // the interpreter raises the fault
        if (((pc & ~0xFFCULL) | (uint64_t(cur_el) << 2)) != fetch_key) return 0;
    }
    const uint8_t* code = fetch_host + (pc & 0xFFF);
    const uint64_t key = static_cast<uint64_t>(code - ram.data());
    if (blocks.empty()) { blocks.assign(BLOCKS, Block{M64, 0, 0}); ops.resize(OPS); words.resize(OPS); }
    Block& blk = blocks[((key >> 2) ^ (key >> 17)) & (BLOCKS - 1)];
    bool fresh = blk.key == key;
    if (fresh) {
        const uint32_t* have = &words[blk.first];
        for (uint32_t j = 0, m = blk.n ? blk.n : 1; j < m; ++j) {
            uint32_t w; std::memcpy(&w, code + 4 * j, 4);
            if (w != have[j]) { fresh = false; break; }
        }
    }
    if (!fresh) build(blk, key, code, (0x1000 - (pc & 0xFFF)) / 4);
    if (!blk.n) return 0;
    const uint32_t done = exec(&ops[blk.first], blk.n);
    steps += done; insns += done;
    return done;
}
} // namespace dec
