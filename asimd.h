// ARMv8.0 Advanced SIMD and scalar FP data processing that neon_ops.h skipped or got wrong.
// Included by virt_boot_wasm.cpp; tried first for every instruction in the SIMD/FP space.
// Returns false for anything it does not own. Checked against QEMU (tools/fuzz/).
#pragma once
#include <cmath>
#include <type_traits>

namespace asimd {
typedef __int128 i128;

static inline uint64_t emask(uint32_t es) { return es >= 64 ? ~0ULL : ((1ULL << es) - 1); }
static inline uint64_t get(const U128& v, uint32_t es, uint32_t i) {
    const uint32_t b = i * es; return ((b < 64 ? v.lo >> b : v.hi >> (b - 64)) & emask(es));
}
static inline void put(U128& v, uint32_t es, uint32_t i, uint64_t x) {
    const uint32_t b = i * es; uint64_t& h = b < 64 ? v.lo : v.hi;
    h = (h & ~(emask(es) << (b & 63))) | ((x & emask(es)) << (b & 63));
}
static inline i128 ext(uint64_t x, uint32_t es, bool uns) {
    if (uns) return (i128)x;
    return (i128)(int64_t)(x << (64 - es)) >> (64 - es);
}
static inline uint64_t sat(i128 v, uint32_t es, bool uns) {
    const i128 lo = uns ? 0 : -((i128)1 << (es - 1));
    const i128 hi = uns ? (((i128)1 << es) - 1) : (((i128)1 << (es - 1)) - 1);
    return (uint64_t)(v < lo ? lo : v > hi ? hi : v) & emask(es);
}
// SSHL/USHL and their rounding / saturating forms (negative shift = right).
static inline uint64_t shl(uint64_t x, int sh, uint32_t es, bool uns, bool round, bool saturate, bool out_uns) {
    const i128 v = ext(x, es, uns);
    if (sh >= 0) {
        if (!saturate) return sh >= (int)es ? 0 : (x << sh) & emask(es);
        if (v == 0) return 0;
        if (sh >= (int)es) return sat(v < 0 ? -((i128)1 << 100) : ((i128)1 << 100), es, out_uns);
        return sat(v * ((i128)1 << sh), es, out_uns);
    }
    const int rs = -sh;
    i128 r;
    if (rs > (int)es + 1) r = (!round && v < 0) ? -1 : 0;
    else r = (v + (round ? (i128)1 << (rs - 1) : 0)) >> rs;
    return saturate ? sat(r, es, out_uns) : (uint64_t)r & emask(es);
}

// ---------------------------------------------------------------- floating point (ARM NaN rules)
template <class T> struct FT;
template <> struct FT<float>  { typedef uint32_t U; static const U sign = 0x80000000u, quiet = 0x00400000u, dnan = 0x7FC00000u; static const int frac = 23, emax = 255, bias = 127; };
template <> struct FT<double> { typedef uint64_t U; static const U sign = 0x8000000000000000ull, quiet = 0x0008000000000000ull, dnan = 0x7FF8000000000000ull; static const int frac = 52, emax = 2047, bias = 1023; };
template <class T> static inline T F(uint64_t b) { typename FT<T>::U u = (typename FT<T>::U)b; T f; std::memcpy(&f, &u, sizeof f); return f; }
template <class T> static inline uint64_t B(T f) { typename FT<T>::U u; std::memcpy(&u, &f, sizeof u); return u; }
template <class T> static inline bool isnan_(uint64_t b) { return std::isnan(F<T>(b)); }
template <class T> static inline bool issnan(uint64_t b) { return isnan_<T>(b) && !(b & FT<T>::quiet); }
template <class T> static inline uint64_t res(T r) { return std::isnan(r) ? (uint64_t)FT<T>::dnan : B<T>(r); }
template <class T> static inline bool nan2(uint64_t a, uint64_t b, uint64_t& out) {
    if (issnan<T>(a)) out = a | FT<T>::quiet; else if (issnan<T>(b)) out = b | FT<T>::quiet;
    else if (isnan_<T>(a)) out = a; else if (isnan_<T>(b)) out = b; else return false;
    return true;
}
enum Op2 { ADD, SUB, MUL, DIV, MAX, MIN, MAXNM, MINNM, MULX, ABD, RECPS, RSQRTS, NMUL };
template <class T> static uint64_t fop(Op2 op, uint64_t a, uint64_t b) {
    typedef FT<T> K;
    if (op == RECPS || op == RSQRTS) a ^= K::sign;
    if (op == MAXNM || op == MINNM) { // a lone quiet NaN is ignored
        const uint64_t inf = B<T>(std::numeric_limits<T>::infinity()) | (op == MAXNM ? (uint64_t)K::sign : 0);
        const bool qa = isnan_<T>(a) && !issnan<T>(a), qb = isnan_<T>(b) && !issnan<T>(b);
        if (qa && !qb) a = inf; else if (qb && !qa) b = inf;
        op = op == MAXNM ? MAX : MIN;
    }
    uint64_t n;
    if (nan2<T>(a, b, n)) { if (op == ABD) n &= ~(uint64_t)K::sign; if (op == NMUL) n ^= K::sign; return n; }
    const T x = F<T>(a), y = F<T>(b);
    const bool inf0 = (std::isinf(x) && y == 0) || (std::isinf(y) && x == 0);
    switch (op) {
    case ADD: return res<T>(x + y);
    case SUB: return res<T>(x - y);
    case MUL: return res<T>(x * y);
    case NMUL: return res<T>(x * y) ^ (uint64_t)K::sign;
    case DIV: return res<T>(x / y);
    case MAX: case MIN:
        if (x == y) return op == MAX ? (a & b) : (a | b); // +0 / -0
        return (x > y) == (op == MAX) ? a : b;
    case MULX:
        if (inf0) return B<T>((T)2) | ((a ^ b) & K::sign);
        return res<T>(x * y);
    case ABD: return res<T>(x - y) & ~(uint64_t)K::sign;
    case RECPS: return inf0 ? B<T>((T)2) : res<T>(std::fma(x, y, (T)2));
    case RSQRTS: {
        if (inf0) return B<T>((T)1.5);
        T r = std::fma(x, y, (T)3);
        if (std::isfinite(r) && std::fabs(r) >= (T)1) return res<T>(r / 2);
        // small results: halve the operands' product before rounding
        return res<T>(std::fabs(x) >= std::fabs(y) ? std::fma(x / 2, y, (T)1.5) : std::fma(x, y / 2, (T)1.5));
    }
    default: return 0;
    }
}
// addend + n * m, fused
template <class T> static uint64_t fmla(uint64_t d, uint64_t n, uint64_t m) {
    const T x = F<T>(n), y = F<T>(m);
    const bool inf0 = (std::isinf(x) && y == 0) || (std::isinf(y) && x == 0);
    if (issnan<T>(d)) return d | FT<T>::quiet;
    if (issnan<T>(n)) return n | FT<T>::quiet;
    if (issnan<T>(m)) return m | FT<T>::quiet;
    if (isnan_<T>(d)) return inf0 ? (uint64_t)FT<T>::dnan : d;
    if (isnan_<T>(n)) return n;
    if (isnan_<T>(m)) return m;
    return res<T>(std::fma(x, y, F<T>(d)));
}
template <class T> static uint64_t fsqrt_(uint64_t a) {
    if (isnan_<T>(a)) return a | FT<T>::quiet;
    return res<T>(std::sqrt(F<T>(a)));
}
// rounding: 0 nearest-even, 1 +inf, 2 -inf, 3 zero, 4 nearest-away
template <class T> static T fround(T x, int mode) {
    T r = std::trunc(x), d = x - r;
    switch (mode) {
    case 0: if (std::fabs(d) > (T)0.5 || (std::fabs(d) == (T)0.5 && std::fmod(r, (T)2) != 0)) r += std::copysign((T)1, x); break;
    case 1: if (d > 0) r += 1; break;
    case 2: if (d < 0) r -= 1; break;
    case 4: if (std::fabs(d) >= (T)0.5) r += std::copysign((T)1, x); break;
    default: break;
    }
    return std::copysign(r, x);
}
template <class T> static uint64_t frint(uint64_t a, int mode) {
    if (isnan_<T>(a)) return a | FT<T>::quiet;
    const T x = F<T>(a);
    return std::isinf(x) ? a : B<T>(fround<T>(x, mode));
}
template <class T> static uint64_t toint(uint64_t a, int mode, uint32_t es, bool uns, int fbits) {
    const T x = F<T>(a);
    if (std::isnan(x)) return 0;
    double v = fround<double>(std::ldexp((double)x, fbits), mode);
    const double hi = std::ldexp(1.0, uns ? es : es - 1), lo = uns ? 0.0 : -hi;
    if (v >= hi) return uns ? emask(es) : emask(es) >> 1;
    if (v <= lo) return uns ? 0 : (1ULL << (es - 1));
    return (uns ? (uint64_t)v : (uint64_t)(int64_t)v) & emask(es);
}
template <class T> static uint64_t fromint(uint64_t a, uint32_t es, bool uns, int fbits) {
    const T r = uns ? (T)a : (T)(int64_t)ext(a, es, false);
    return B<T>((T)std::ldexp(r, -fbits));
}
static inline uint32_t to_half(uint32_t f) { // round to nearest even
    const uint32_t s = (f >> 16) & 0x8000u, exp = (f >> 23) & 0xFF, frac = f & 0x7FFFFF;
    if (exp == 0xFF) return frac ? s | 0x7E00u | (frac >> 13) : s | 0x7C00u;
    const int e = (int)exp - 112;
    if (e >= 31) return s | 0x7C00u;
    if (e < -10) return s;
    const uint32_t mant = frac | 0x800000, shift = e <= 0 ? 14 - e : 13;
    uint32_t h = e <= 0 ? mant >> shift : ((uint32_t)e << 10) | (frac >> 13);
    const uint32_t rest = mant & ((1u << shift) - 1), half = 1u << (shift - 1);
    if (rest > half || (rest == half && (h & 1))) ++h;
    return s | h;
}
static inline uint32_t from_half(uint32_t h) {
    const uint32_t s = (h & 0x8000u) << 16, exp = (h >> 10) & 31, frac = h & 0x3FF;
    if (exp == 31) return frac ? s | 0x7FC00000u | (frac << 13) : s | 0x7F800000u;
    if (!exp) return s | (uint32_t)B<float>((float)frac * (1.0f / 16777216.0f));
    return s | ((exp + 112) << 23) | (frac << 13);
}
static inline uint32_t recip_est(uint32_t a) { a = a * 2 + 1; return (((1u << 19) / a) + 1) >> 1; }
static inline uint32_t rsqrt_est(uint32_t a) {
    if (a < 256) a = a * 2 + 1; else a = (((a >> 1) << 1) + 1) * 2;
    uint32_t b = 512;
    while ((uint64_t)a * (b + 1) * (b + 1) < (1ull << 28)) ++b;
    return (b + 1) / 2;
}
template <class T> static uint64_t frecpe(uint64_t a) {
    typedef FT<T> K; const int W = sizeof(T) * 8;
    if (isnan_<T>(a)) return a | K::quiet;
    const T x = F<T>(a); const uint64_t s = a & K::sign;
    if (std::isinf(x)) return s;
    if (x == 0) return s | B<T>(std::numeric_limits<T>::infinity());
    if (std::fabs(x) < std::ldexp((T)1, -(K::bias + 1))) return s | B<T>(std::numeric_limits<T>::infinity());
    uint64_t frac = (a & ((1ull << K::frac) - 1)) << (52 - K::frac);
    int exp = (int)((a >> K::frac) & (uint64_t)K::emax);
    if (exp == 0) { if (!(frac >> 51)) { exp = -1; frac = (frac << 2) & ((1ull << 52) - 1); } else frac = (frac << 1) & ((1ull << 52) - 1); }
    const uint32_t est = recip_est(0x100u | (uint32_t)(frac >> 44));
    int rexp = (W == 32 ? 253 : 2045) - exp;
    uint64_t rf = (uint64_t)(est & 0xFF) << 44;
    if (rexp == 0) rf = (1ull << 51) | (rf >> 1);
    else if (rexp == -1) { rf = (1ull << 50) | (rf >> 2); rexp = 0; }
    return s | ((uint64_t)rexp << K::frac) | (rf >> (52 - K::frac));
}
template <class T> static uint64_t frsqrte(uint64_t a) {
    typedef FT<T> K;
    if (isnan_<T>(a)) return a | K::quiet;
    const T x = F<T>(a);
    if (x == 0) return (a & K::sign) | B<T>(std::numeric_limits<T>::infinity());
    if (a & K::sign) return K::dnan;
    if (std::isinf(x)) return 0;
    uint64_t frac = (a & ((1ull << K::frac) - 1)) << (52 - K::frac);
    int exp = (int)((a >> K::frac) & (uint64_t)K::emax);
    if (exp == 0) { while (!(frac >> 51)) { frac <<= 1; --exp; } frac = (frac << 1) & ((1ull << 52) - 1); }
    const uint32_t scaled = (exp & 1) ? (0x80u | (uint32_t)(frac >> 45)) : (0x100u | (uint32_t)(frac >> 44));
    const int rexp = (3 * K::bias - 1 - exp) / 2;
    return ((uint64_t)rexp << K::frac) | ((uint64_t)(rsqrt_est(scaled) & 0xFF) << (K::frac - 8));
}
template <class T> static uint64_t frecpx(uint64_t a) {
    typedef FT<T> K;
    if (isnan_<T>(a)) return a | K::quiet;
    const uint64_t exp = (a >> K::frac) & (uint64_t)K::emax;
    return (a & K::sign) | ((exp ? (~exp) & (uint64_t)K::emax : (uint64_t)K::emax - 1) << K::frac);
}
#define FP(sz, call) ((sz) ? call(double) : call(float))

// ---------------------------------------------------------------- groups
struct Ctx { uint32_t rd, rn, rm, size, U, Q; bool scalar; };

static bool three_same(const Ctx& c, uint32_t op) {
    const U128 n = vregs[c.rn], m = vregs[c.rm], d = vregs[c.rd];
    U128 r{0, 0};
    if (op >= 0x18) { // floating point
        const bool a = c.size & 2, sz = c.size & 1;
        const uint32_t es = sz ? 64 : 32, lanes = c.scalar ? 1 : (c.Q ? 128 : 64) / es;
        const uint32_t key = (c.U << 6) | ((uint32_t)a << 5) | op;
        int code = -1; bool pair = false, fused = false, neg = false, cmp = false;
        switch (key) {
        case 0x18: code = MAXNM; break; case 0x38: code = MINNM; break;
        case 0x19: fused = true; break;  case 0x39: fused = neg = true; break;
        case 0x1A: code = ADD; break;    case 0x3A: code = SUB; break;
        case 0x1B: code = MULX; break;   case 0x1E: code = MAX; break; case 0x3E: code = MIN; break;
        case 0x1F: code = RECPS; break;  case 0x3F: code = RSQRTS; break;
        case 0x58: code = MAXNM; pair = true; break; case 0x78: code = MINNM; pair = true; break;
        case 0x5A: code = ADD; pair = true; break;   case 0x7A: code = ABD; break;
        case 0x5B: code = MUL; break;    case 0x5F: code = DIV; break;
        case 0x5E: code = MAX; pair = true; break;   case 0x7E: code = MIN; pair = true; break;
        case 0x1C: case 0x5C: case 0x5D: case 0x7C: case 0x7D: cmp = true; break;
        default: return false;
        }
        for (uint32_t i = 0; i < lanes; ++i) {
            uint64_t x = get(n, es, i), y = get(m, es, i), v = 0;
            if (pair) { const U128& s = i < lanes / 2 ? n : m; const uint32_t j = (i % (lanes / 2)) * 2; x = get(s, es, j); y = get(s, es, j + 1); }
            if (cmp) {
                double p = sz ? F<double>(x) : F<float>(x), q = sz ? F<double>(y) : F<float>(y);
                if (key == 0x5D || key == 0x7D) { p = std::fabs(p); q = std::fabs(q); }
                const bool t = key == 0x1C ? p == q : (key == 0x5C || key == 0x5D) ? p >= q : p > q;
                v = t ? emask(es) : 0;
            } else if (fused) {
                if (neg) x ^= sz ? (uint64_t)FT<double>::sign : (uint64_t)FT<float>::sign;
#define C(T) fmla<T>(get(d, es, i), x, y)
                v = FP(sz, C);
#undef C
            } else {
#define C(T) fop<T>((Op2)code, x, y)
                v = FP(sz, C);
#undef C
            }
            put(r, es, i, v);
        }
        vregs[c.rd] = r; return true;
    }
    if (op == 0x03) { // bitwise
        uint64_t* out[2] = {&r.lo, &r.hi};
        const uint64_t ns[2] = {n.lo, n.hi}, ms[2] = {m.lo, m.hi}, ds[2] = {d.lo, d.hi};
        for (int k = 0; k < (c.Q ? 2 : 1); ++k) {
            const uint64_t x = ns[k], y = ms[k], z = ds[k];
            if (!c.U) *out[k] = c.size == 0 ? x & y : c.size == 1 ? x & ~y : c.size == 2 ? x | y : x | ~y;
            else *out[k] = c.size == 0 ? x ^ y : c.size == 1 ? (z & x) | (~z & y) : c.size == 2 ? (y & x) | (~y & z) : (~y & x) | (y & z);
        }
        vregs[c.rd] = r; return true;
    }
    const uint32_t es = 8u << c.size, lanes = c.scalar ? 1 : (c.Q ? 128 : 64) / es;
    const bool uns = c.U;
    for (uint32_t i = 0; i < lanes; ++i) {
        uint64_t x = get(n, es, i), y = get(m, es, i), v = 0;
        if (op == 0x14 || op == 0x15 || (op == 0x17 && !c.U)) { // pairwise
            const U128& s = i < lanes / 2 ? n : m; const uint32_t j = (i % (lanes / 2)) * 2; x = get(s, es, j); y = get(s, es, j + 1);
        }
        const i128 a = ext(x, es, uns), b = ext(y, es, uns), z = ext(get(d, es, i), es, uns);
        const int sh = (int8_t)(y & 0xFF);
        switch (op) {
        case 0x00: v = (uint64_t)((a + b) >> 1); break;
        case 0x01: v = sat(a + b, es, uns); break;
        case 0x02: v = (uint64_t)((a + b + 1) >> 1); break;
        case 0x04: v = (uint64_t)((a - b) >> 1); break;
        case 0x05: v = sat(a - b, es, uns); break;
        case 0x06: v = a > b ? ~0ULL : 0; break;
        case 0x07: v = a >= b ? ~0ULL : 0; break;
        case 0x08: v = shl(x, sh, es, uns, false, false, uns); break;
        case 0x09: v = shl(x, sh, es, uns, false, true, uns); break;
        case 0x0A: v = shl(x, sh, es, uns, true, false, uns); break;
        case 0x0B: v = shl(x, sh, es, uns, true, true, uns); break;
        case 0x0C: v = (uint64_t)(a > b ? a : b); break;
        case 0x0D: v = (uint64_t)(a < b ? a : b); break;
        case 0x0E: v = (uint64_t)(a > b ? a - b : b - a); break;
        case 0x0F: v = (uint64_t)(z + (a > b ? a - b : b - a)); break;
        case 0x10: v = c.U ? x - y : x + y; break;
        case 0x11: v = (c.U ? x == y : (x & y) != 0) ? ~0ULL : 0; break;
        case 0x12: v = c.U ? get(d, es, i) - x * y : get(d, es, i) + x * y; break;
        case 0x13:
            if (c.U) { v = 0; for (int k = 0; k < 8; ++k) if (y >> k & 1) v ^= x << k; }
            else v = x * y;
            break;
        case 0x14: v = (uint64_t)(a > b ? a : b); break;
        case 0x15: v = (uint64_t)(a < b ? a : b); break;
        case 0x16: v = sat((2 * ext(x, es, false) * ext(y, es, false) + (c.U ? (i128)1 << (es - 1) : 0)) >> es, es, false); break;
        case 0x17: if (c.U) return false; v = x + y; break;
        default: return false;
        }
        put(r, es, i, v);
    }
    vregs[c.rd] = r; return true;
}

static bool three_diff(const Ctx& c, uint32_t op) {
    if (op > 0xE || c.size == 3) return false;
    const U128 n = vregs[c.rn], m = vregs[c.rm], d = vregs[c.rd];
    const uint32_t es = 8u << c.size, w = es * 2, lanes = c.scalar ? 1 : 64 / es, off = (!c.scalar && c.Q) ? lanes : 0;
    const bool uns = c.U;
    U128 r{0, 0};
    if (op == 4 || op == 6) { // narrow high half (ADDHN, SUBHN and rounding forms)
        if (c.Q) r.lo = d.lo;
        for (uint32_t i = 0; i < lanes; ++i) {
            const uint64_t x = get(n, w, i), y = get(m, w, i);
            const uint64_t s = (op == 4 ? x + y : x - y) + (c.U ? 1ULL << (es - 1) : 0);
            put(r, es, i + off, (s & emask(w)) >> es);
        }
        vregs[c.rd] = r; return true;
    }
    for (uint32_t i = 0; i < lanes; ++i) {
        const uint64_t x = get(n, es, i + off), y = get(m, es, i + off), z = get(d, w, i);
        const i128 b = ext(y, es, uns);
        const i128 a = (op == 1 || op == 3) ? ext(get(n, w, i), w, uns) : ext(x, es, uns);
        uint64_t v = 0;
        switch (op) {
        case 0: case 1: v = (uint64_t)(a + b); break;
        case 2: case 3: v = (uint64_t)(a - b); break;
        case 5: v = z + (uint64_t)(a > b ? a - b : b - a); break;
        case 7: v = (uint64_t)(a > b ? a - b : b - a); break;
        case 8: v = z + (uint64_t)(a * b); break;
        case 10: v = z - (uint64_t)(a * b); break;
        case 12: v = (uint64_t)(a * b); break;
        case 9: case 11: case 13: {
            const i128 p = ext(sat(2 * ext(x, es, false) * ext(y, es, false), w, false), w, false);
            v = op == 13 ? (uint64_t)p : sat(ext(z, w, false) + (op == 9 ? p : -p), w, false);
            break;
        }
        case 14: v = 0; for (int k = 0; k < 8; ++k) if (y >> k & 1) v ^= x << k; break;
        default: return false;
        }
        put(r, w, i, v);
    }
    vregs[c.rd] = r; return true;
}

static bool two_misc(const Ctx& c, uint32_t op) {
    const U128 n = vregs[c.rn], d = vregs[c.rd];
    U128 r{0, 0};
    const bool a = c.size & 2, sz = c.size & 1;
    if ((op >= 0x0C && op <= 0x0F && a) || op >= 0x16) {
        const uint32_t es = sz ? 64 : 32, lanes = c.scalar ? 1 : (c.Q ? 128 : 64) / es;
        if (op == 0x16 || op == 0x17) { // FCVTN / FCVTXN / FCVTL, double <-> single only
            if (a) return false;
            if (!sz) {
                if (c.U || c.scalar) return false;
                if (op == 0x17) { // FCVTL: half -> single
                    for (uint32_t i = 0; i < 4; ++i) put(r, 32, i, from_half((uint32_t)get(n, 16, i + (c.Q ? 4 : 0))));
                    vregs[c.rd] = r; return true;
                }
                if (c.Q) r.lo = d.lo;
                for (uint32_t i = 0; i < 4; ++i) put(r, 16, i + (c.Q ? 4 : 0), to_half((uint32_t)get(n, 32, i)));
                vregs[c.rd] = r; return true;
            }
            const uint32_t cnt = c.scalar ? 1 : 2, off = (!c.scalar && c.Q) ? 2 : 0;
            if (op == 0x17) {
                for (uint32_t i = 0; i < 2; ++i) {
                    const uint64_t x = get(n, 32, i + off);
                    put(r, 64, i, isnan_<float>(x) ? ((x & 0x80000000ull) << 32) | 0x7FF8000000000000ull | ((x & 0x3FFFFFull) << 29) : B<double>((double)F<float>(x)));
                }
            } else {
                if (c.Q && !c.scalar) r.lo = d.lo;
                for (uint32_t i = 0; i < cnt; ++i) {
                    const uint64_t x = get(n, 64, i);
                    uint64_t out;
                    if (isnan_<double>(x)) out = ((x >> 32) & 0x80000000ull) | 0x7FC00000ull | ((x >> 29) & 0x3FFFFFull);
                    else {
                        float f = (float)F<double>(x);
                        if (c.U && (double)f != F<double>(x)) { // round to odd
                            uint32_t u = (uint32_t)B<float>(f);
                            if (std::isinf(f) || std::fabs((double)f) > std::fabs(F<double>(x))) --u;
                            f = F<float>(u | 1u);
                        }
                        out = B<float>(f);
                    }
                    put(r, 32, i + off, out);
                }
            }
            vregs[c.rd] = r; return true;
        }
        for (uint32_t i = 0; i < lanes; ++i) {
            const uint64_t x = get(n, es, i); uint64_t v = 0;
            const uint64_t sign = sz ? (uint64_t)FT<double>::sign : (uint64_t)FT<float>::sign;
            const double f = sz ? F<double>(x) : F<float>(x);
#define RINT(T) frint<T>(x, mode)
#define TOI(T) toint<T>(x, mode, es, c.U, 0)
#define FROMI(T) fromint<T>(x, es, c.U, 0)
            int mode = 0;
            switch (op) {
            case 0x0C: v = (c.U ? f >= 0 : f > 0) ? emask(es) : 0; break;
            case 0x0D: v = (c.U ? f <= 0 : f == 0) ? emask(es) : 0; break;
            case 0x0E: if (c.U) return false; v = f < 0 ? emask(es) : 0; break;
            case 0x0F: v = c.U ? x ^ sign : x & ~sign; break;
            case 0x18: mode = a ? 1 : (c.U ? 4 : 0); if (a && c.U) return false; v = FP(sz, RINT); break;
            case 0x19: mode = a ? (c.U ? (int)((sr_vals[SR(3,3,4,4,0)] >> 22) & 3) : 3) : (c.U ? (int)((sr_vals[SR(3,3,4,4,0)] >> 22) & 3) : 2); v = FP(sz, RINT); break;
            case 0x1A: mode = a ? 1 : 0; v = FP(sz, TOI); break;
            case 0x1B: mode = a ? 3 : 2; v = FP(sz, TOI); break;
            case 0x1C:
                if (!a) { mode = 4; v = FP(sz, TOI); }
                else { // URECPE / URSQRTE
                    const uint32_t u = (uint32_t)x;
                    if (!c.U) v = (u & 0x80000000u) ? (uint64_t)recip_est(u >> 23) << 23 : 0xFFFFFFFFull;
                    else v = (u >> 30) ? (uint64_t)rsqrt_est(u >> 23) << 23 : 0xFFFFFFFFull;
                }
                break;
            case 0x1D:
                if (!a) v = FP(sz, FROMI);
                else {
#define RE(T) frecpe<T>(x)
#define SE(T) frsqrte<T>(x)
                    v = c.U ? FP(sz, SE) : FP(sz, RE);
                }
                break;
            case 0x1F:
                if (!a) return false;
                if (c.U) {
#define SQ(T) fsqrt_<T>(x)
                    v = FP(sz, SQ);
                } else {
#define RX(T) frecpx<T>(x)
                    v = FP(sz, RX);
                }
                break;
            default: return false;
            }
#undef RINT
#undef TOI
#undef FROMI
#undef RE
#undef SE
#undef SQ
#undef RX
            put(r, es, i, v);
        }
        vregs[c.rd] = r; return true;
    }
    const uint32_t es = 8u << c.size, total = c.Q ? 128 : 64, lanes = c.scalar ? 1 : total / es;
    if (op == 0x00 || (op == 0x01 && !c.U)) { // REV64 / REV32 / REV16
        const uint32_t container = op == 1 ? 16 : (c.U ? 32 : 64), per = container / es;
        for (uint32_t i = 0; i < lanes; ++i) put(r, es, i, get(n, es, i - (i % per) + per - 1 - (i % per)));
        vregs[c.rd] = r; return true;
    }
    if (op == 0x02 || op == 0x06) { // pairwise long add (accumulate)
        for (uint32_t i = 0; i < lanes / 2; ++i) {
            const i128 s = ext(get(n, es, 2 * i), es, c.U) + ext(get(n, es, 2 * i + 1), es, c.U);
            put(r, es * 2, i, (uint64_t)s + (op == 6 ? get(d, es * 2, i) : 0));
        }
        vregs[c.rd] = r; return true;
    }
    if (op == 0x12 || op == 0x14 || op == 0x13) { // narrowing moves and SHLL
        if (c.size == 3) return false;
        const uint32_t half = c.scalar ? 1 : 64 / es, off = (!c.scalar && c.Q) ? half : 0;
        if (op == 0x13 && c.U) {
            for (uint32_t i = 0; i < half; ++i) put(r, es * 2, i, get(n, es, i + off) << es);
        } else {
            if (c.Q && !c.scalar) r.lo = d.lo;
            for (uint32_t i = 0; i < half; ++i) {
                const uint64_t x = get(n, es * 2, i); uint64_t v;
                if (op == 0x12) v = c.U ? sat(ext(x, es * 2, false), es, true) : x;          // SQXTUN / XTN
                else if (op == 0x14) v = sat(ext(x, es * 2, c.U), es, c.U);                  // SQXTN / UQXTN
                else return false;
                put(r, es, i + off, v);
            }
        }
        vregs[c.rd] = r; return true;
    }
    if (op == 0x05 && c.U && c.size == 1) { // RBIT: works on bytes
        for (uint32_t i = 0; i < total / 8; ++i) {
            const uint64_t x = get(n, 8, i); uint64_t v = 0;
            for (int k = 0; k < 8; ++k) v |= ((x >> k) & 1) << (7 - k);
            put(r, 8, i, v);
        }
        vregs[c.rd] = r; return true;
    }
    for (uint32_t i = 0; i < lanes; ++i) {
        const uint64_t x = get(n, es, i); uint64_t v = 0;
        const i128 s = ext(x, es, false);
        switch (op) {
        case 0x03: v = c.U ? sat(ext(get(d, es, i), es, true) + ext(x, es, false), es, true)    // USQADD
                           : sat(ext(get(d, es, i), es, false) + ext(x, es, true), es, false);  // SUQADD
            break;
        case 0x04:
            if (c.U) v = x ? (uint64_t)__builtin_clzll(x) - (64 - es) : es;
            else { const uint64_t y = (x ^ (x >> 1)) & emask(es - 1); v = (y ? (uint64_t)__builtin_clzll(y) - (64 - es) : es) - 1; }
            break;
        case 0x05:
            if (!c.U) v = __builtin_popcountll(x);
            else v = ~x;
            break;
        case 0x07: v = sat(c.U ? -s : (s < 0 ? -s : s), es, false); break;
        case 0x08: v = (c.U ? s >= 0 : s > 0) ? ~0ULL : 0; break;
        case 0x09: v = (c.U ? s <= 0 : s == 0) ? ~0ULL : 0; break;
        case 0x0A: if (c.U) return false; v = s < 0 ? ~0ULL : 0; break;
        case 0x0B: v = (uint64_t)(c.U ? -s : (s < 0 ? -s : s)); break;
        default: return false;
        }
        put(r, es, i, v);
    }
    vregs[c.rd] = r; return true;
}

static bool across_or_pairwise(const Ctx& c, uint32_t op) {
    const U128 n = vregs[c.rn];
    U128 r{0, 0};
    const bool a = c.size & 2, sz = c.size & 1;
    if (op == 0x0C || op == 0x0F || (op == 0x0D && c.scalar)) {
        if (!c.U) return false;
        const Op2 f = op == 0x0C ? (a ? MINNM : MAXNM) : op == 0x0F ? (a ? MIN : MAX) : ADD;
        if (c.scalar) {
            const uint32_t es = sz ? 64 : 32;
#define C(T) fop<T>(f, get(n, es, 0), get(n, es, 1))
            put(r, es, 0, FP(sz, C));
#undef C
        } else {
            const uint64_t lo = fop<float>(f, get(n, 32, 0), get(n, 32, 1)), hi = fop<float>(f, get(n, 32, 2), get(n, 32, 3));
            put(r, 32, 0, fop<float>(f, lo, hi));
        }
        vregs[c.rd] = r; return true;
    }
    if (c.scalar) {
        if (op != 0x1B || c.U) return false;
        r.lo = n.lo + n.hi; vregs[c.rd] = r; return true;
    }
    const uint32_t es = 8u << c.size, lanes = (c.Q ? 128 : 64) / es;
    i128 acc = ext(get(n, es, 0), es, c.U);
    for (uint32_t i = 1; i < lanes; ++i) {
        const i128 x = ext(get(n, es, i), es, c.U);
        if (op == 0x03 || op == 0x1B) acc += x;
        else if (op == 0x0A) acc = x > acc ? x : acc;
        else if (op == 0x1A) acc = x < acc ? x : acc;
        else return false;
    }
    put(r, op == 0x03 ? es * 2 : es, 0, (uint64_t)acc);
    vregs[c.rd] = r; return true;
}

static bool by_element(const Ctx& c, uint32_t w) {
    const uint32_t op = (w >> 12) & 0xF, L = (w >> 21) & 1, M = (w >> 20) & 1, H = (w >> 11) & 1;
    const U128 n = vregs[c.rn], d = vregs[c.rd];
    U128 r{0, 0};
    const bool fp = (!c.U && (op == 1 || op == 5 || op == 9)) || (c.U && op == 9);
    if (fp) {
        if (!(c.size & 2)) return false;
        const bool sz = c.size & 1;
        const uint32_t es = sz ? 64 : 32, lanes = c.scalar ? 1 : (c.Q ? 128 : 64) / es;
        const uint64_t y = get(vregs[(w >> 16) & 31], es, sz ? H : (H << 1) | L);
        for (uint32_t i = 0; i < lanes; ++i) {
            uint64_t x = get(n, es, i), v;
            if (op == 9) {
#define C(T) fop<T>(c.U ? MULX : MUL, x, y)
                v = FP(sz, C);
#undef C
            } else {
                if (op == 5) x ^= sz ? (uint64_t)FT<double>::sign : (uint64_t)FT<float>::sign;
#define C(T) fmla<T>(get(d, es, i), x, y)
                v = FP(sz, C);
#undef C
            }
            put(r, es, i, v);
        }
        vregs[c.rd] = r; return true;
    }
    if (c.size != 1 && c.size != 2) return false;
    const uint32_t es = 8u << c.size;
    const uint32_t idx = c.size == 1 ? (H << 2) | (L << 1) | M : (H << 1) | L;
    const uint64_t y = get(vregs[c.size == 1 ? (w >> 16) & 15 : (w >> 16) & 31], es, idx);
    const bool is_long = op == 2 || op == 3 || op == 6 || op == 7 || op == 10 || op == 11;
    if (is_long) {
        const bool dbl = op == 3 || op == 7 || op == 11;
        if (dbl && c.U) return false;
        const uint32_t ws = es * 2, lanes = c.scalar ? 1 : 64 / es, off = (!c.scalar && c.Q) ? lanes : 0;
        for (uint32_t i = 0; i < lanes; ++i) {
            const uint64_t x = get(n, es, i + off), z = get(d, ws, i); uint64_t v;
            if (dbl) {
                const i128 p = ext(sat(2 * ext(x, es, false) * ext(y, es, false), ws, false), ws, false);
                v = op == 11 ? (uint64_t)p : sat(ext(z, ws, false) + (op == 3 ? p : -p), ws, false);
            } else {
                const uint64_t p = (uint64_t)(ext(x, es, c.U) * ext(y, es, c.U));
                v = op == 2 ? z + p : op == 6 ? z - p : p;
            }
            put(r, ws, i, v);
        }
        vregs[c.rd] = r; return true;
    }
    const uint32_t lanes = c.scalar ? 1 : (c.Q ? 128 : 64) / es;
    for (uint32_t i = 0; i < lanes; ++i) {
        const uint64_t x = get(n, es, i), z = get(d, es, i); uint64_t v;
        if (c.U && op == 0) v = z + x * y;
        else if (c.U && op == 4) v = z - x * y;
        else if (!c.U && op == 8) v = x * y;
        else if (!c.U && (op == 12 || op == 13)) v = sat((2 * ext(x, es, false) * ext(y, es, false) + (op == 13 ? (i128)1 << (es - 1) : 0)) >> es, es, false);
        else return false;
        put(r, es, i, v);
    }
    vregs[c.rd] = r; return true;
}

static bool shift_imm(const Ctx& c, uint32_t w) {
    const uint32_t immh = (w >> 19) & 15, immhb = (w >> 16) & 127, op = (w >> 11) & 31;
    const uint32_t es = immh & 8 ? 64 : immh & 4 ? 32 : immh & 2 ? 16 : 8;
    const int rsh = 2 * (int)es - (int)immhb, lsh = (int)immhb - (int)es;
    const U128 n = vregs[c.rn], d = vregs[c.rd];
    U128 r{0, 0};
    if (op >= 0x10 && op <= 0x13) { // narrowing right shifts
        if (es == 64) return false;
        const uint32_t half = c.scalar ? 1 : 64 / es, off = (!c.scalar && c.Q) ? half : 0;
        const bool round = op & 1;
        const bool in_uns = (op >= 0x12) && c.U, out_uns = c.U;
        if (c.Q && !c.scalar) r.lo = d.lo;
        for (uint32_t i = 0; i < half; ++i) {
            const uint64_t x = get(n, es * 2, i);
            const i128 v = (ext(x, es * 2, in_uns) + (round ? (i128)1 << (rsh - 1) : 0)) >> rsh;
            const bool plain = op <= 0x11 && !c.U;
            put(r, es, i + off, plain ? (uint64_t)v : sat(v, es, out_uns));
        }
        vregs[c.rd] = r; return true;
    }
    if (op == 0x14) { // SSHLL / USHLL
        if (es == 64) return false;
        const uint32_t half = 64 / es, off = c.Q ? half : 0;
        for (uint32_t i = 0; i < half; ++i) put(r, es * 2, i, (uint64_t)ext(get(n, es, i + off), es, c.U) << lsh);
        vregs[c.rd] = r; return true;
    }
    const uint32_t lanes = c.scalar ? 1 : (c.Q ? 128 : 64) / es;
    for (uint32_t i = 0; i < lanes; ++i) {
        const uint64_t x = get(n, es, i), z = get(d, es, i); uint64_t v;
        switch (op) {
        case 0x00: v = shl(x, -rsh, es, c.U, false, false, c.U); break;
        case 0x02: v = z + shl(x, -rsh, es, c.U, false, false, c.U); break;
        case 0x04: v = shl(x, -rsh, es, c.U, true, false, c.U); break;
        case 0x06: v = z + shl(x, -rsh, es, c.U, true, false, c.U); break;
        case 0x08: { if (!c.U) return false; const uint64_t mask = rsh >= 64 ? 0 : emask(es) >> rsh; v = (z & ~mask) | (rsh >= 64 ? 0 : (x >> rsh)); break; }
        case 0x0A:
            if (!c.U) v = x << lsh;
            else { const uint64_t mask = (emask(es) << lsh) & emask(es); v = (z & ~mask) | ((x << lsh) & mask); }
            break;
        case 0x0C: if (!c.U) return false; v = shl(x, lsh, es, false, false, true, true); break;
        case 0x0E: v = shl(x, lsh, es, c.U, false, true, c.U); break;
        case 0x1C: case 0x1F: {
            if (es < 32) return false;
            const bool sz = es == 64;
#define TOI(T) toint<T>(x, 3, es, c.U, rsh)
#define FROMI(T) fromint<T>(x, es, c.U, rsh)
            v = op == 0x1F ? FP(sz, TOI) : FP(sz, FROMI);
#undef TOI
#undef FROMI
            break;
        }
        default: return false;
        }
        put(r, es, i, v);
    }
    vregs[c.rd] = r; return true;
}

// Scalar FP: the two- and three-source operations and FSQRT.
static bool scalar_fp(uint32_t w) {
    const uint32_t type = (w >> 22) & 3, rd = w & 31, rn = (w >> 5) & 31, rm = (w >> 16) & 31;
    if (type > 1) return false;
    const bool sz = type == 1;
    const uint32_t es = sz ? 64 : 32;
    const uint64_t sign = sz ? (uint64_t)FT<double>::sign : (uint64_t)FT<float>::sign;
    U128 r{0, 0};
    if ((w & 0xFF000000u) == 0x1F000000u) { // FMADD FMSUB FNMADD FNMSUB
        const uint32_t o1 = (w >> 21) & 1, o0 = (w >> 15) & 1, ra = (w >> 10) & 31;
        uint64_t x = get(vregs[rn], es, 0), y = get(vregs[rm], es, 0), z = get(vregs[ra], es, 0);
        if (o1 != o0) x ^= sign;
        if (o1) z ^= sign;
#define C(T) fmla<T>(z, x, y)
        put(r, es, 0, FP(sz, C));
#undef C
    } else if ((w & 0xFF200C00u) == 0x1E200800u) { // two source
        static const Op2 ops[9] = {MUL, DIV, ADD, SUB, MAX, MIN, MAXNM, MINNM, NMUL};
        const uint32_t op = (w >> 12) & 15;
        if (op > 8) return false;
#define C(T) fop<T>(ops[op], get(vregs[rn], es, 0), get(vregs[rm], es, 0))
        put(r, es, 0, FP(sz, C));
#undef C
    } else if ((w & 0xFF3FFC00u) == 0x1E21C000u) { // FSQRT
#define C(T) fsqrt_<T>(get(vregs[rn], es, 0))
        put(r, es, 0, FP(sz, C));
#undef C
    } else return false;
    vregs[rd] = r; return true;
}
#undef FP
} // namespace asimd

static bool exec_asimd(uint32_t w) {
    using namespace asimd;
    if ((w & 0x5F000000u) == 0x1E000000u || (w & 0x5F000000u) == 0x1F000000u) return scalar_fp(w);
    const bool scalar = (w & 0xD0000000u) == 0x50000000u;
    if (!scalar && (w & 0x90000000u) != 0) return false;
    const uint32_t top = (w >> 24) & 0x1F;
    if (top != (scalar ? 0x1Eu : 0x0Eu) && top != (scalar ? 0x1Fu : 0x0Fu)) return false;
    Ctx c{w & 31, (w >> 5) & 31, (w >> 16) & 31, (w >> 22) & 3, (w >> 29) & 1, (w >> 30) & 1, scalar};
    const uint32_t b10 = (w >> 10) & 1;
    if (top & 1) { // 01111
        if (!b10) return by_element(c, w);
        if (((w >> 23) & 1) || !((w >> 19) & 15)) return false;
        return shift_imm(c, w);
    }
    if (!((w >> 21) & 1)) return false; // copy, permute, table, extract: neon_ops.h
    if (b10) return three_same(c, (w >> 11) & 31);
    if (!((w >> 11) & 1)) return three_diff(c, (w >> 12) & 15);
    const uint32_t group = (w >> 17) & 31, op = (w >> 12) & 31;
    if (group == 0x10) return two_misc(c, op);
    if (group == 0x18) return across_or_pairwise(c, op);
    return false;
}
