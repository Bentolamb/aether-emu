#pragma once
#include <cstdint>
#include <cstring>
#include <cmath>

static inline uint64_t v_mask_bits(uint32_t bits) {
    return (bits == 64U) ? M64 : ((1ULL << bits) - 1ULL);
}

static inline uint64_t v_get_lane(const U128& v, uint32_t esz, uint32_t idx) {
    uint32_t bit = idx * esz * 8U;
    uint64_t src = (bit >= 64U) ? v.hi : v.lo;
    return (src >> (bit & 63U)) & v_mask_bits(esz * 8U);
}

static inline void v_set_lane(U128& v, uint32_t esz, uint32_t idx, uint64_t val) {
    uint32_t bit = idx * esz * 8U;
    uint64_t& dst = (bit >= 64U) ? v.hi : v.lo;
    uint32_t sh = bit & 63U;
    uint64_t m = v_mask_bits(esz * 8U);
    dst = (dst & ~(m << sh)) | ((val & m) << sh);
}

static inline void v_to_bytes(const U128& v, uint8_t b[16]) {
    std::memcpy(b, &v.lo, 8);
    std::memcpy(b + 8, &v.hi, 8);
}

static inline U128 v_from_bytes(const uint8_t b[16]) {
    U128 v;
    std::memcpy(&v.lo, b, 8);
    std::memcpy(&v.hi, b + 8, 8);
    return v;
}

static inline uint64_t v_read_safe(uint64_t addr, uint32_t nb) {
    if (((addr & 0xFFFULL) + nb) <= 0x1000ULL) return mem_read(addr, nb);
    uint64_t v = 0;
    for (uint32_t i = 0; i < nb; ++i) v |= (mem_read(addr + i, 1) & 0xFFULL) << (i * 8U);
    return v;
}

static inline void v_write_safe(uint64_t addr, uint64_t val, uint32_t nb) {
    if (((addr & 0xFFFULL) + nb) <= 0x1000ULL) { mem_write(addr, val, nb); return; }
    for (uint32_t i = 0; i < nb; ++i) mem_write(addr + i, (val >> (i * 8U)) & 0xFFULL, 1);
}

static inline void v_read_buf(uint64_t addr, uint8_t* out, uint32_t len) {
    uint32_t pos = 0;
    while (pos < len) {
        uint32_t pg_rem = static_cast<uint32_t>(0x1000ULL - ((addr + pos) & 0xFFFULL));
        uint32_t rem = len - pos;
        uint32_t chunk = (rem >= 8U && pg_rem >= 8U) ? 8U :
                         (rem >= 4U && pg_rem >= 4U) ? 4U :
                         (rem >= 2U && pg_rem >= 2U) ? 2U : 1U;
        uint64_t val = mem_read(addr + pos, chunk);
        std::memcpy(out + pos, &val, chunk);
        pos += chunk;
    }
}

static inline void v_write_buf(uint64_t addr, const uint8_t* in, uint32_t len) {
    uint32_t pos = 0;
    while (pos < len) {
        uint32_t pg_rem = static_cast<uint32_t>(0x1000ULL - ((addr + pos) & 0xFFFULL));
        uint32_t rem = len - pos;
        uint32_t chunk = (rem >= 8U && pg_rem >= 8U) ? 8U :
                         (rem >= 4U && pg_rem >= 4U) ? 4U :
                         (rem >= 2U && pg_rem >= 2U) ? 2U : 1U;
        uint64_t val = 0;
        std::memcpy(&val, in + pos, chunk);
        mem_write(addr + pos, val, chunk);
        pos += chunk;
    }
}

static inline uint32_t v_popcnt8(uint32_t x) {
    uint32_t c = 0;
    x &= 0xFFU;
    while (x) { x &= x - 1U; ++c; }
    return c;
}

static inline uint32_t v_rbit8(uint32_t x) {
    uint32_t r = 0;
    for (int i = 0; i < 8; ++i) r = (r << 1) | ((x >> i) & 1U);
    return r;
}

static inline uint64_t v_expand_imm8_to_bytes(uint32_t imm8) {
    uint64_t r = 0;
    for (int i = 0; i < 8; ++i) {
        if ((imm8 >> i) & 1U) r |= 0xFFULL << (i * 8);
    }
    return r;
}

static inline uint64_t v_fmov_imm_f32(uint32_t imm8) {
    uint32_t a = (imm8 >> 7) & 1U, b = (imm8 >> 6) & 1U, rest = imm8 & 0x3FU;
    uint32_t f = (a << 31) | ((b ^ 1U) << 30) | ((b ? 0x1FU : 0U) << 25) | (rest << 19);
    return (uint64_t(f) << 32) | f;
}

static inline uint64_t v_fmov_imm_f64(uint32_t imm8) {
    uint64_t a = (imm8 >> 7) & 1ULL, b = (imm8 >> 6) & 1ULL, rest = imm8 & 0x3FULL;
    return (a << 63) | ((b ^ 1ULL) << 62) | ((b ? 0xFFULL : 0ULL) << 54) | (rest << 48);
}


static inline uint64_t v_sat_uadd(uint64_t x, uint64_t y, uint32_t bits) {
    uint64_t m = v_mask_bits(bits);
    x &= m; y &= m;
    uint64_t sum = x + y;
    return (sum < x || sum > m) ? m : sum;
}

static inline uint64_t v_sat_usub(uint64_t x, uint64_t y, uint32_t bits) {
    uint64_t m = v_mask_bits(bits);
    x &= m; y &= m;
    return (x >= y) ? (x - y) : 0ULL;
}

static inline uint64_t v_sat_sadd(uint64_t x, uint64_t y, uint32_t bits) {
    uint64_t m = v_mask_bits(bits);
    int64_t sx = sext(x, bits), sy = sext(y, bits);
    int64_t hi = static_cast<int64_t>(v_mask_bits(bits - 1U));
    int64_t lo = -hi - 1;
    if (sy > 0 && sx > hi - sy) return static_cast<uint64_t>(hi) & m;
    if (sy < 0 && sx < lo - sy) return static_cast<uint64_t>(lo) & m;
    return (static_cast<uint64_t>(sx) + static_cast<uint64_t>(sy)) & m;
}

static inline uint64_t v_sat_ssub(uint64_t x, uint64_t y, uint32_t bits) {
    uint64_t m = v_mask_bits(bits);
    int64_t sx = sext(x, bits), sy = sext(y, bits);
    int64_t hi = static_cast<int64_t>(v_mask_bits(bits - 1U));
    int64_t lo = -hi - 1;
    if (sy < 0 && sx > hi + sy) return static_cast<uint64_t>(hi) & m;
    if (sy > 0 && sx < lo + sy) return static_cast<uint64_t>(lo) & m;
    return (static_cast<uint64_t>(sx) - static_cast<uint64_t>(sy)) & m;
}

static inline uint64_t v_pmull64(uint64_t a, uint64_t b, uint64_t& hi_out) {
    uint64_t lo = 0, hi = 0;
    for (uint32_t i = 0; i < 64U; ++i) {
        if ((b >> i) & 1ULL) {
            lo ^= a << i;
            if (i) hi ^= a >> (64U - i);
        }
    }
    hi_out = hi;
    return lo;
}

static inline uint64_t v_pmull8(uint8_t a, uint8_t b) {
    uint64_t r = 0;
    for (uint32_t i = 0; i < 8U; ++i)
        if ((b >> i) & 1U) r ^= uint64_t(a) << i;
    return r;
}

static inline uint64_t v_ashr1_i64(int64_t d) {
    uint64_t u = static_cast<uint64_t>(d);
    return (d < 0) ? ((u >> 1) | (1ULL << 63)) : (u >> 1);
}

static bool exec_neon_ldst(uint32_t w) {
    // Cheap exit for plain integer/FP loads and stores: only bits 29:24 = 08, 0C, 0D, 19 or 38 can match below.
    if (!((0x0100000002003100ULL >> ((w >> 24) & 63U)) & 1ULL)) return false;
    // 1. Multiple structures: LD1..4 / ST1..4 (0x0Cxxxxxx)
    if ((w & 0xBF200000U) == 0x0C000000U) {
        uint32_t Q = (w >> 30) & 1U, WB = (w >> 23) & 1U, L = (w >> 22) & 1U;
        uint32_t rm = (w >> 16) & 0x1FU, op = (w >> 12) & 0xFU, sz = (w >> 10) & 3U;
        uint32_t rn = (w >> 5) & 0x1FU, rt = w & 0x1FU;
        uint32_t nreg = 0, selem = 0;
        switch (op) {
            case 0x7: nreg = 1; selem = 1; break;
            case 0xA: nreg = 2; selem = 1; break;
            case 0x6: nreg = 3; selem = 1; break;
            case 0x2: nreg = 4; selem = 1; break;
            case 0x8: nreg = 2; selem = 2; break;
            case 0x4: nreg = 3; selem = 3; break;
            case 0x0: nreg = 4; selem = 4; break;
            default: return false;
        }
        uint32_t esz = 1U << sz;
        uint32_t dsz = Q ? 16U : 8U;
        uint32_t n_el = dsz / esz;
        if (n_el == 0) return false;
        uint32_t total = nreg * dsz;
        uint64_t addr = r_reg(rn, 1, true);
        uint8_t buf[64];
        if (L) {
            v_read_buf(addr, buf, total);
            U128 out[4] = {};
            if (selem == 1) {
                for (uint32_t r = 0; r < nreg; ++r) {
                    std::memcpy(&out[r].lo, buf + r * dsz, 8);
                    if (Q) std::memcpy(&out[r].hi, buf + r * dsz + 8, 8);
                }
            } else {
                uint32_t pos = 0;
                for (uint32_t e = 0; e < n_el; ++e) {
                    for (uint32_t s = 0; s < selem; ++s) {
                        uint64_t val = 0;
                        std::memcpy(&val, buf + pos, esz);
                        v_set_lane(out[s], esz, e, val);
                        pos += esz;
                    }
                }
            }
            for (uint32_t r = 0; r < nreg; ++r) vregs[(rt + r) & 31U] = out[r];
        } else {
            if (selem == 1) {
                for (uint32_t r = 0; r < nreg; ++r) {
                    const U128& v = vregs[(rt + r) & 31U];
                    std::memcpy(buf + r * dsz, &v.lo, 8);
                    if (Q) std::memcpy(buf + r * dsz + 8, &v.hi, 8);
                }
            } else {
                uint32_t pos = 0;
                for (uint32_t e = 0; e < n_el; ++e) {
                    for (uint32_t s = 0; s < selem; ++s) {
                        uint64_t val = v_get_lane(vregs[(rt + s) & 31U], esz, e);
                        std::memcpy(buf + pos, &val, esz);
                        pos += esz;
                    }
                }
            }
            v_write_buf(addr, buf, total);
        }
        if (WB) {
            uint64_t off = (rm == 31U) ? total : r_reg(rm, 1);
            w_reg(rn, addr + off, 1, true);
        }
        return true;
    }

    // 2. Single structure / replicate: LD1..4 / ST1..4 / LD1..4R (0x0Dxxxxxx)
    if ((w & 0xBF000000U) == 0x0D000000U) {
        uint32_t Q = (w >> 30) & 1U, WB = (w >> 23) & 1U, L = (w >> 22) & 1U, R = (w >> 21) & 1U;
        uint32_t rm = (w >> 16) & 0x1FU, op = (w >> 13) & 7U, S = (w >> 12) & 1U, sz = (w >> 10) & 3U;
        uint32_t rn = (w >> 5) & 0x1FU, rt = w & 0x1FU;
        uint64_t addr = r_reg(rn, 1, true);
        if (op == 6U) {
            if (!L) return false;
            uint32_t selem = (S << 1) + R + 1U;
            uint32_t esz = 1U << sz;
            uint32_t dsz = Q ? 16U : 8U;
            uint32_t n_el = dsz / esz;
            U128 out[4] = {};
            for (uint32_t s = 0; s < selem; ++s) {
                uint64_t val = v_read_safe(addr + s * esz, esz);
                for (uint32_t e = 0; e < n_el; ++e) v_set_lane(out[s], esz, e, val);
            }
            for (uint32_t s = 0; s < selem; ++s) vregs[(rt + s) & 31U] = out[s];
            if (WB) w_reg(rn, addr + ((rm == 31U) ? (selem * esz) : r_reg(rm, 1)), 1, true);
            return true;
        }
        if (op <= 5U) {
            uint32_t selem = ((op & 1U) << 1) + R + 1U;
            uint32_t esz = 0, idx = 0;
            uint32_t base_op = op & ~1U;
            if (base_op == 0U) { esz = 1U; idx = (Q << 3) | (S << 2) | sz; }
            else if (base_op == 2U) { if (sz & 1U) return false; esz = 2U; idx = (Q << 2) | (S << 1) | (sz >> 1); }
            else if (sz == 1U) { esz = 8U; idx = Q; }
            else if ((sz & 1U) == 0U) { esz = 4U; idx = (Q << 1) | S; }
            else return false;
            if (L) {
                uint64_t vals[4];
                for (uint32_t s = 0; s < selem; ++s) vals[s] = v_read_safe(addr + s * esz, esz);
                for (uint32_t s = 0; s < selem; ++s) v_set_lane(vregs[(rt + s) & 31U], esz, idx, vals[s]);
            } else {
                for (uint32_t s = 0; s < selem; ++s)
                    v_write_safe(addr + s * esz, v_get_lane(vregs[(rt + s) & 31U], esz, idx), esz);
            }
            if (WB) w_reg(rn, addr + ((rm == 31U) ? (selem * esz) : r_reg(rm, 1)), 1, true);
            return true;
        }
        return false;
    }

    // 3. FEAT_LRCPC: LDAPRB / LDAPRH / LDAPR
    if ((w & 0x3FFFFC00U) == 0x38BFC000U) {
        uint32_t sz = (w >> 30) & 3U, nb = 1U << sz;
        uint32_t rn = (w >> 5) & 0x1FU, rt = w & 0x1FU;
        w_reg(rt, mem_read(r_reg(rn, 1, true), nb), sz == 3U);
        return true;
    }

    // 4. FEAT_LRCPC2: STLUR* / LDAPUR* / LDAPURS*
    if ((w & 0x3F200C00U) == 0x19000000U) {
        uint32_t sz = (w >> 30) & 3U, opc = (w >> 22) & 3U;
        uint32_t rn = (w >> 5) & 0x1FU, rt = w & 0x1FU;
        uint32_t nb = 1U << sz;
        uint64_t addr = r_reg(rn, 1, true) + static_cast<uint64_t>(sext((w >> 12) & 0x1FFU, 9));
        if (opc == 0U) { mem_write(addr, r_reg(rt, sz == 3U), nb); return true; }
        if (opc == 1U) { w_reg(rt, mem_read(addr, nb), sz == 3U); return true; }
        if (opc == 2U && sz <= 2U) { w_reg(rt, static_cast<uint64_t>(sext(mem_read(addr, nb), nb * 8U)), 1); return true; }
        if (opc == 3U && sz <= 1U) { w_reg(rt, static_cast<uint64_t>(sext(mem_read(addr, nb), nb * 8U)), 0); return true; }
        return false;
    }

    // 5. FEAT_LSE: CAS / CASA / CASL / CASAL
    if ((w & 0x3FA07C00U) == 0x08A07C00U) {
        uint32_t sz = (w >> 30) & 3U, nb = 1U << sz;
        uint32_t rs = (w >> 16) & 0x1FU, rn = (w >> 5) & 0x1FU, rt = w & 0x1FU;
        bool is64 = (sz == 3U);
        uint64_t addr = r_reg(rn, 1, true);
        uint64_t mask = v_mask_bits(nb * 8U);
        uint64_t expected = r_reg(rs, is64) & mask;
        uint64_t oldv = mem_read(addr, nb) & mask;
        if (oldv == expected) mem_write(addr, r_reg(rt, is64) & mask, nb);
        w_reg(rs, oldv, is64);
        return true;
    }

    // 5b. FEAT_LSE: CASP / CASPA / CASPL / CASPAL (32-bit or 64-bit pair)
    if ((w & 0xBFA07C00U) == 0x08207C00U) {
        bool is64 = ((w >> 30) & 1U) != 0;
        uint32_t nb = is64 ? 8U : 4U;
        uint32_t rs = (w >> 16) & 0x1FU, rn = (w >> 5) & 0x1FU, rt = w & 0x1FU;
        uint64_t addr = r_reg(rn, 1, true);
        uint64_t mask = is64 ? M64 : M32;
        uint64_t exp0 = r_reg(rs, is64) & mask;
        uint64_t exp1 = r_reg((rs + 1U) & 31U, is64) & mask;
        uint64_t old0 = mem_read(addr, nb) & mask;
        uint64_t old1 = mem_read(addr + nb, nb) & mask;
        if (old0 == exp0 && old1 == exp1) {
            uint64_t new0 = r_reg(rt, is64) & mask;
            uint64_t new1 = r_reg((rt + 1U) & 31U, is64) & mask;
            mem_write(addr, new0, nb);
            mem_write(addr + nb, new1, nb);
        }
        w_reg(rs, old0, is64);
        w_reg((rs + 1U) & 31U, old1, is64);
        return true;
    }

    // 6. FEAT_LSE: SWP / LDADD / LDCLR / LDEOR / LDSET / LDSMAX / LDSMIN / LDUMAX / LDUMIN
    if ((w & 0x3F200C00U) == 0x38200000U) {
        uint32_t sz = (w >> 30) & 3U, nb = 1U << sz;
        uint32_t rs = (w >> 16) & 0x1FU, rn = (w >> 5) & 0x1FU, rt = w & 0x1FU;
        uint32_t opc = (w >> 12) & 0xFU;
        bool is64 = (sz == 3U);
        uint32_t bits = nb * 8U;
        uint64_t mask = v_mask_bits(bits);
        uint64_t addr = r_reg(rn, 1, true);
        uint64_t oldv = mem_read(addr, nb) & mask;
        uint64_t operand = r_reg(rs, is64) & mask;
        uint64_t newv = 0;
        switch (opc) {
            case 0x0: newv = oldv + operand; break;
            case 0x1: newv = oldv & ~operand; break;
            case 0x2: newv = oldv ^ operand; break;
            case 0x3: newv = oldv | operand; break;
            case 0x4: newv = (sext(oldv, bits) >= sext(operand, bits)) ? oldv : operand; break;
            case 0x5: newv = (sext(oldv, bits) <= sext(operand, bits)) ? oldv : operand; break;
            case 0x6: newv = (oldv >= operand) ? oldv : operand; break;
            case 0x7: newv = (oldv <= operand) ? oldv : operand; break;
            case 0x8: newv = operand; break;
            default: return false;
        }
        mem_write(addr, newv & mask, nb);
        w_reg(rt, oldv, is64);
        return true;
    }

    return false;
}

static bool exec_neon(uint32_t w) {
    uint32_t rd = w & 0x1FU, rn = (w >> 5) & 0x1FU, rm = (w >> 16) & 0x1FU;
    uint32_t Q = (w >> 30) & 1U, U = (w >> 29) & 1U, sz = (w >> 22) & 3U;

    // 0. DUP (scalar, element), e.g. "mov d19, v3.d[1]" (used by the kernel NEON SHA-256)
    if ((w & 0xFFE0FC00U) == 0x5E000400U) {
        uint32_t imm5 = rm, s = 0;
        while (s < 4U && !((imm5 >> s) & 1U)) ++s;
        if (s > 3U) return false;
        uint32_t idx = imm5 >> (s + 1U), bits = 8U << s;
        uint64_t half = (idx * bits >= 64U) ? vregs[rn].hi : vregs[rn].lo;
        uint64_t v = half >> ((idx * bits) & 63U);
        if (bits < 64U) v &= (1ULL << bits) - 1ULL;
        vregs[rd] = {v, 0ULL};
        return true;
    }

    // 1. AdvSIMD modified immediate (MOVI, MVNI, ORR, BIC, FMOV vec)
    if ((w & 0x9FF80C00U) == 0x0F000400U) {
        uint32_t op = U;
        uint32_t cmode = (w >> 12) & 0xFU;
        uint32_t imm8 = (((w >> 16) & 7U) << 5) | ((w >> 5) & 0x1FU);
        uint64_t imm64 = 0;
        if ((cmode >> 1) < 4U) {
            uint64_t v = uint64_t(imm8) << ((cmode >> 1) * 8U);
            imm64 = (v << 32) | v;
        } else if ((cmode >> 1) == 4U) {
            uint64_t v = imm8;
            imm64 = (v << 48) | (v << 32) | (v << 16) | v;
        } else if ((cmode >> 1) == 5U) {
            uint64_t v = uint64_t(imm8) << 8;
            imm64 = (v << 48) | (v << 32) | (v << 16) | v;
        } else if (cmode == 0xCU) {
            uint64_t v = (uint64_t(imm8) << 8) | 0xFFULL;
            imm64 = (v << 32) | v;
        } else if (cmode == 0xDU) {
            uint64_t v = (uint64_t(imm8) << 16) | 0xFFFFULL;
            imm64 = (v << 32) | v;
        } else if (cmode == 0xEU) {
            if (op == 0U) {
                imm64 = uint64_t(imm8) * 0x0101010101010101ULL;
            } else {
                imm64 = v_expand_imm8_to_bytes(imm8);
            }
        } else {
            if (op == 0U) imm64 = v_fmov_imm_f32(imm8);
            else if (Q) imm64 = v_fmov_imm_f64(imm8);
            else return false;
        }
        U128 res = {imm64, Q ? imm64 : 0ULL};
        if (cmode < 0xCU && (cmode & 1U)) {
            const U128& cur = vregs[rd];
            if (op == 0U) res = {cur.lo | imm64, Q ? (cur.hi | imm64) : 0ULL};
            else          res = {cur.lo & ~imm64, Q ? (cur.hi & ~imm64) : 0ULL};
        } else if (cmode < 0xEU && op == 1U) {
            res = {~imm64, Q ? ~imm64 : 0ULL};
        }
        vregs[rd] = res;
        return true;
    }

    // 2. AdvSIMD shift by immediate (immh != 0)
    if ((w & 0x9F800400U) == 0x0F000400U) {
        uint32_t immh = (w >> 19) & 0xFU;
        uint32_t immb = (w >> 16) & 7U;
        uint32_t op = (w >> 11) & 0x1FU;
        if (!immh) return false;
        uint32_t ctz = (immh & 8U) ? 3U : (immh & 4U) ? 2U : (immh & 2U) ? 1U : 0U;
        uint32_t esz = 1U << ctz;
        uint32_t bits = esz * 8U;
        uint32_t raw = (immh << 3) | immb;
        const U128& src = vregs[rn];
        if (op == 0x00U || op == 0x08U) {  // SSHR, USHR, SRI
            if (op == 0x08U && !U) return false;
            uint32_t rsh = (2U * bits) - raw;
            uint32_t n = (Q ? 16U : 8U) / esz;
            uint64_t m = v_mask_bits(bits);
            U128 out = (op == 0x08U) ? vregs[rd] : U128{0, 0};
            if (op == 0x08U && !Q) out.hi = 0;
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t a = v_get_lane(src, esz, i);
                uint64_t val;
                if (U) val = (rsh >= bits) ? 0ULL : (a >> rsh);
                else {
                    int64_t sa = sext(a, bits);
                    val = (rsh >= bits) ? ((sa < 0) ? m : 0ULL) : (static_cast<uint64_t>(sa >> rsh) & m);
                }
                if (op == 0x08U) {
                    uint64_t keep = (rsh >= bits) ? 0ULL : (m >> rsh);
                    val = (v_get_lane(out, esz, i) & ~keep) | (val & keep);
                }
                v_set_lane(out, esz, i, val);
            }
            vregs[rd] = out;
            return true;
        }
        if (op == 0x0AU) {  // SHL, SLI
            uint32_t lsh = raw - bits;
            uint32_t n = (Q ? 16U : 8U) / esz;
            uint64_t m = v_mask_bits(bits);
            U128 out = U ? vregs[rd] : U128{0, 0};
            if (U && !Q) out.hi = 0;
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t a = v_get_lane(src, esz, i);
                uint64_t val = (lsh >= bits) ? 0ULL : ((a << lsh) & m);
                if (U) {
                    uint64_t keep = (lsh >= bits) ? 0ULL : ((m << lsh) & m);
                    val = (v_get_lane(out, esz, i) & ~keep) | val;
                }
                v_set_lane(out, esz, i, val);
            }
            vregs[rd] = out;
            return true;
        }
        if (op == 0x10U && !U && esz <= 4U) {  // SHRN / SHRN2
            uint32_t rsh = (2U * bits) - raw;
            uint32_t s_esz = esz * 2U;
            uint32_t n = 8U / esz;
            U128 out = Q ? vregs[rd] : U128{0, 0};
            uint32_t base = Q ? n : 0U;
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t a = v_get_lane(src, s_esz, i);
                v_set_lane(out, esz, base + i, (rsh >= s_esz * 8U) ? 0ULL : (a >> rsh));
            }
            vregs[rd] = out;
            return true;
        }
        if (op == 0x14U && esz <= 4U) {  // SSHLL / USHLL
            uint32_t lsh = raw - bits;
            uint32_t d_esz = esz * 2U;
            uint32_t n = 8U / esz;
            uint32_t base = Q ? n : 0U;
            U128 out = {0, 0};
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t a = v_get_lane(src, esz, base + i);
                uint64_t ext = U ? a : static_cast<uint64_t>(sext(a, bits));
                v_set_lane(out, d_esz, i, (ext << lsh) & v_mask_bits(d_esz * 8U));
            }
            vregs[rd] = out;
            return true;
        }
        return false;
    }

    // 3. AdvSIMD scalar shift by immediate (D only: SSHR, USHR, SHL)
    if ((w & 0xDF800400U) == 0x5F000400U) {
        uint32_t immh = (w >> 19) & 0xFU, immb = (w >> 16) & 7U, op = (w >> 11) & 0x1FU;
        if (!(immh & 8U)) return false;
        uint32_t raw = (immh << 3) | immb;
        uint64_t a = vregs[rn].lo;
        if (op == 0x00U) {
            uint32_t rsh = 128U - raw;
            uint64_t r = U ? ((rsh >= 64U) ? 0ULL : (a >> rsh))
                           : ((rsh >= 64U) ? (int64_t(a) < 0 ? M64 : 0ULL) : static_cast<uint64_t>(int64_t(a) >> rsh));
            vregs[rd] = {r, 0};
            return true;
        }
        if (op == 0x0AU && !U) {
            uint32_t lsh = raw - 64U;
            vregs[rd] = {(lsh >= 64U) ? 0ULL : (a << lsh), 0};
            return true;
        }
        return false;
    }

    // 4. AdvSIMD copy (DUP elem/gen, INS elem/gen, SMOV, UMOV)
    if ((w & 0x9FE08400U) == 0x0E000400U) {
        uint32_t op = U;
        uint32_t imm5 = (w >> 16) & 0x1FU;
        uint32_t imm4 = (w >> 11) & 0xFU;
        uint32_t ctz = 0;
        while (ctz < 4U && !((imm5 >> ctz) & 1U)) ++ctz;
        if (ctz >= 4U) return false;
        uint32_t esz = 1U << ctz;
        uint32_t n = (Q ? 16U : 8U) / esz;
        if (op == 0U && imm4 == 0U) {  // DUP elem
            uint32_t idx = imm5 >> (ctz + 1U);
            uint64_t val = v_get_lane(vregs[rn], esz, idx);
            U128 out = {0, 0};
            for (uint32_t i = 0; i < n; ++i) v_set_lane(out, esz, i, val);
            vregs[rd] = out;
            return true;
        }
        if (op == 0U && imm4 == 1U) {  // DUP gen
            uint64_t val = r_reg(rn, esz == 8U);
            U128 out = {0, 0};
            for (uint32_t i = 0; i < n; ++i) v_set_lane(out, esz, i, val);
            vregs[rd] = out;
            return true;
        }
        if (op == 0U && imm4 == 3U) {  // INS gen
            uint32_t idx = imm5 >> (ctz + 1U);
            v_set_lane(vregs[rd], esz, idx, r_reg(rn, esz == 8U));
            return true;
        }
        if (op == 0U && imm4 == 5U) {  // SMOV
            uint32_t idx = imm5 >> (ctz + 1U);
            uint64_t val = static_cast<uint64_t>(sext(v_get_lane(vregs[rn], esz, idx), esz * 8U));
            w_reg(rd, val, Q);
            return true;
        }
        if (op == 0U && imm4 == 7U) {  // UMOV
            uint32_t idx = imm5 >> (ctz + 1U);
            w_reg(rd, v_get_lane(vregs[rn], esz, idx), Q);
            return true;
        }
        if (op == 1U) {  // INS elem
            uint32_t dst_idx = imm5 >> (ctz + 1U);
            uint32_t src_idx = imm4 >> ctz;
            uint64_t val = v_get_lane(vregs[rn], esz, src_idx);
            v_set_lane(vregs[rd], esz, dst_idx, val);
            return true;
        }
        return false;
    }

    // 5. AdvSIMD three same (bitwise, ADD/SUB, MUL, CMP, MIN/MAX, pairwise, shift)
    if ((w & 0x9F200400U) == 0x0E200400U) {
        uint32_t op = (w >> 11) & 0x1FU;
        const U128& a = vregs[rn];
        const U128& b = vregs[rm];
        if (op == 0x03U) {  // Bitwise logical
            const U128& d = vregs[rd];
            U128 out;
            if (!U) {
                if (sz == 0) out = {a.lo & b.lo, a.hi & b.hi};
                else if (sz == 1) out = {a.lo & ~b.lo, a.hi & ~b.hi};
                else if (sz == 2) out = {a.lo | b.lo, a.hi | b.hi};
                else out = {a.lo | ~b.lo, a.hi | ~b.hi};
            } else {
                if (sz == 0) out = {a.lo ^ b.lo, a.hi ^ b.hi};
                else if (sz == 1) out = {(a.lo & d.lo) | (b.lo & ~d.lo), (a.hi & d.hi) | (b.hi & ~d.hi)};
                else if (sz == 2) out = {(a.lo & b.lo) | (d.lo & ~b.lo), (a.hi & b.hi) | (d.hi & ~b.hi)};
                else out = {(a.lo & ~b.lo) | (d.lo & b.lo), (a.hi & ~b.hi) | (d.hi & b.hi)};
            }
            if (!Q) out.hi = 0;
            vregs[rd] = out;
            return true;
        }
        uint32_t esz = 1U << sz;
        uint32_t bits = esz * 8U;
        uint32_t n = (Q ? 16U : 8U) / esz;
        uint64_t m = v_mask_bits(bits);
        U128 out = {0, 0};
        if (op == 0x10U) {  // ADD / SUB
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t x = v_get_lane(a, esz, i), y = v_get_lane(b, esz, i);
                v_set_lane(out, esz, i, (U ? (x - y) : (x + y)) & m);
            }
            vregs[rd] = out; return true;
        }
        if (op == 0x13U && !U && esz <= 4U) {  // MUL
            for (uint32_t i = 0; i < n; ++i)
                v_set_lane(out, esz, i, (v_get_lane(a, esz, i) * v_get_lane(b, esz, i)) & m);
            vregs[rd] = out; return true;
        }
        if (op == 0x11U) {  // CMTST / CMEQ
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t x = v_get_lane(a, esz, i), y = v_get_lane(b, esz, i);
                v_set_lane(out, esz, i, (U ? (x == y) : ((x & y) != 0)) ? m : 0ULL);
            }
            vregs[rd] = out; return true;
        }
        if (op == 0x06U || op == 0x07U) {  // CMGT/CMHI, CMGE/CMHS
            bool ge = (op == 0x07U);
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t x = v_get_lane(a, esz, i), y = v_get_lane(b, esz, i);
                bool ok = U ? (ge ? (x >= y) : (x > y))
                            : (ge ? (sext(x, bits) >= sext(y, bits)) : (sext(x, bits) > sext(y, bits)));
                v_set_lane(out, esz, i, ok ? m : 0ULL);
            }
            vregs[rd] = out; return true;
        }
        if ((op == 0x0CU || op == 0x0DU) && esz <= 4U) {  // SMAX/UMAX, SMIN/UMIN
            bool is_min = (op == 0x0DU);
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t x = v_get_lane(a, esz, i), y = v_get_lane(b, esz, i);
                bool pick_x = U ? (is_min ? (x <= y) : (x >= y))
                                : (is_min ? (sext(x, bits) <= sext(y, bits)) : (sext(x, bits) >= sext(y, bits)));
                v_set_lane(out, esz, i, pick_x ? x : y);
            }
            vregs[rd] = out; return true;
        }
        if ((op == 0x14U || op == 0x15U) && esz <= 4U) {  // SMAXP/UMAXP, SMINP/UMINP
            bool is_min = (op == 0x15U);
            uint32_t h = n / 2U;
            for (uint32_t i = 0; i < n; ++i) {
                const U128& src = (i < h) ? a : b;
                uint32_t p = (i < h) ? (i * 2U) : ((i - h) * 2U);
                uint64_t x = v_get_lane(src, esz, p), y = v_get_lane(src, esz, p + 1U);
                bool pick_x = U ? (is_min ? (x <= y) : (x >= y))
                                : (is_min ? (sext(x, bits) <= sext(y, bits)) : (sext(x, bits) >= sext(y, bits)));
                v_set_lane(out, esz, i, pick_x ? x : y);
            }
            vregs[rd] = out; return true;
        }
        if (op == 0x17U && !U && n >= 2U) {  // ADDP
            uint32_t h = n / 2U;
            for (uint32_t i = 0; i < n; ++i) {
                const U128& src = (i < h) ? a : b;
                uint32_t p = (i < h) ? (i * 2U) : ((i - h) * 2U);
                v_set_lane(out, esz, i, (v_get_lane(src, esz, p) + v_get_lane(src, esz, p + 1U)) & m);
            }
            vregs[rd] = out; return true;
        }
        if (op == 0x08U) {  // SSHL / USHL
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t x = v_get_lane(a, esz, i);
                int8_t sh = static_cast<int8_t>(v_get_lane(b, esz, i) & 0xFFU);
                uint64_t res;
                if (sh >= 0) res = (uint32_t(sh) >= bits) ? 0ULL : ((x << sh) & m);
                else {
                    uint32_t rsh = static_cast<uint32_t>(-int(sh));
                    if (U) res = (rsh >= bits) ? 0ULL : (x >> rsh);
                    else {
                        int64_t sx = sext(x, bits);
                        res = (rsh >= bits) ? ((sx < 0) ? m : 0ULL) : (static_cast<uint64_t>(sx >> rsh) & m);
                    }
                }
                v_set_lane(out, esz, i, res);
            }
            vregs[rd] = out; return true;
        }
        if (op == 0x12U && esz <= 4U) {  // MLA / MLS
            U128 cur = vregs[rd];
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t d = v_get_lane(cur, esz, i);
                uint64_t prod = v_get_lane(a, esz, i) * v_get_lane(b, esz, i);
                v_set_lane(out, esz, i, (U ? (d - prod) : (d + prod)) & m);
            }
            vregs[rd] = out; return true;
        }
        if ((op == 0x00U || op == 0x02U || op == 0x04U) && esz <= 4U) {  // SHADD/UHADD, SRHADD/URHADD, SHSUB/UHSUB
            uint64_t rnd = (op == 0x02U) ? 1ULL : 0ULL;
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t x = v_get_lane(a, esz, i), y = v_get_lane(b, esz, i);
                uint64_t r;
                if (op == 0x04U) {
                    int64_t d = U ? (int64_t(x) - int64_t(y)) : (sext(x, bits) - sext(y, bits));
                    r = v_ashr1_i64(d);
                } else if (U) {
                    r = (x + y + rnd) >> 1;
                } else {
                    r = v_ashr1_i64(sext(x, bits) + sext(y, bits) + int64_t(rnd));
                }
                v_set_lane(out, esz, i, r & m);
            }
            vregs[rd] = out; return true;
        }
        if (op == 0x01U || op == 0x05U) {  // SQADD/UQADD, SQSUB/UQSUB
            bool is_sub = (op == 0x05U);
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t x = v_get_lane(a, esz, i), y = v_get_lane(b, esz, i);
                uint64_t r = U ? (is_sub ? v_sat_usub(x, y, bits) : v_sat_uadd(x, y, bits))
                               : (is_sub ? v_sat_ssub(x, y, bits) : v_sat_sadd(x, y, bits));
                v_set_lane(out, esz, i, r);
            }
            vregs[rd] = out; return true;
        }
        if (op == 0x09U) {  // SRSHL / URSHL
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t x = v_get_lane(a, esz, i);
                int8_t sh = static_cast<int8_t>(v_get_lane(b, esz, i) & 0xFFU);
                uint64_t res;
                if (sh >= 0) res = (uint32_t(sh) >= bits) ? 0ULL : ((x << sh) & m);
                else {
                    uint32_t rsh = static_cast<uint32_t>(-int(sh));
                    if (U) {
                        if (rsh > bits) res = 0ULL;
                        else if (rsh == bits) res = (x >> (bits - 1U)) & 1ULL;
                        else res = ((x >> rsh) + ((x >> (rsh - 1U)) & 1ULL)) & m;
                    } else {
                        if (rsh >= bits) res = 0ULL;
                        else {
                            int64_t sx = sext(x, bits);
                            uint64_t round = (x >> (rsh - 1U)) & 1ULL;
                            res = (static_cast<uint64_t>(sx >> rsh) + round) & m;
                        }
                    }
                }
                v_set_lane(out, esz, i, res);
            }
            vregs[rd] = out; return true;
        }
        if ((op == 0x0EU || op == 0x0FU) && esz <= 4U) {  // SABD/UABD, SABA/UABA
            U128 cur = vregs[rd];
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t x = v_get_lane(a, esz, i), y = v_get_lane(b, esz, i);
                uint64_t diff;
                if (U) diff = (x >= y) ? (x - y) : (y - x);
                else {
                    int64_t d = sext(x, bits) - sext(y, bits);
                    diff = static_cast<uint64_t>(d < 0 ? -d : d);
                }
                if (op == 0x0FU) diff += v_get_lane(cur, esz, i);
                v_set_lane(out, esz, i, diff & m);
            }
            vregs[rd] = out; return true;
        }
        return false;
    }

    // 6. AdvSIMD across lanes (UMAXV, SMAXV, UMINV, SMINV, ADDV, SADDLV, UADDLV)
    if ((w & 0x9F3E0C00U) == 0x0E300800U) {
        uint32_t op = (w >> 12) & 0x1FU;
        uint32_t esz = 1U << sz;
        if (esz > 4U) return false;
        uint32_t bits = esz * 8U;
        uint32_t n = (Q ? 16U : 8U) / esz;
        const U128& a = vregs[rn];
        if (op == 0x1BU && !U) {  // ADDV
            uint64_t sum = 0;
            for (uint32_t i = 0; i < n; ++i) sum += v_get_lane(a, esz, i);
            vregs[rd] = {sum & v_mask_bits(bits), 0};
            return true;
        }
        if (op == 0x03U) {  // SADDLV / UADDLV
            uint64_t sum = 0;
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t x = v_get_lane(a, esz, i);
                sum += U ? x : static_cast<uint64_t>(sext(x, bits));
            }
            vregs[rd] = {sum & v_mask_bits(bits * 2U), 0};
            return true;
        }
        if (op == 0x0AU || op == 0x1AU) {  // SMAXV/UMAXV, SMINV/UMINV
            bool is_min = (op == 0x1AU);
            uint64_t best = v_get_lane(a, esz, 0);
            for (uint32_t i = 1; i < n; ++i) {
                uint64_t x = v_get_lane(a, esz, i);
                bool take = U ? (is_min ? (x < best) : (x > best))
                              : (is_min ? (sext(x, bits) < sext(best, bits)) : (sext(x, bits) > sext(best, bits)));
                if (take) best = x;
            }
            vregs[rd] = {best, 0};
            return true;
        }
        return false;
    }

    // 7. AdvSIMD two-reg misc (CNT, NOT, RBIT, REV*, CLZ, CLS, CM* #0, ABS, NEG, XTN)
    if ((w & 0x9F3E0C00U) == 0x0E200800U) {
        uint32_t op = (w >> 12) & 0x1FU;
        uint32_t esz = 1U << sz;
        uint32_t bits = esz * 8U;
        uint32_t n = (Q ? 16U : 8U) / esz;
        uint64_t m = v_mask_bits(bits);
        const U128& a = vregs[rn];
        U128 out = {0, 0};
        if (op == 0x05U && sz == 0U) {  // CNT / NOT
            if (!U) {
                for (uint32_t i = 0; i < (Q ? 16U : 8U); ++i)
                    v_set_lane(out, 1, i, v_popcnt8(static_cast<uint32_t>(v_get_lane(a, 1, i))));
            } else {
                out = {~a.lo, Q ? ~a.hi : 0ULL};
            }
            vregs[rd] = out; return true;
        }
        if (op == 0x01U && U && sz == 0U) {  // RBIT
            for (uint32_t i = 0; i < (Q ? 16U : 8U); ++i)
                v_set_lane(out, 1, i, v_rbit8(static_cast<uint32_t>(v_get_lane(a, 1, i))));
            vregs[rd] = out; return true;
        }
        if ((op == 0x00U) || (op == 0x01U && !U && sz == 0U)) {  // REV64, REV32, REV16
            uint32_t grp = (op == 0x01U) ? 2U : (U ? 4U : 8U);
            if (esz >= grp) return false;
            uint32_t per = grp / esz;
            for (uint32_t i = 0; i < n; ++i) {
                uint32_t base = (i / per) * per;
                v_set_lane(out, esz, i, v_get_lane(a, esz, base + per - 1U - (i - base)));
            }
            vregs[rd] = out; return true;
        }
        if (op == 0x04U && esz <= 4U) {  // CLS / CLZ
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t x = v_get_lane(a, esz, i);
                if (U) v_set_lane(out, esz, i, bits - bit_len(x));
                else {
                    uint64_t t = ((x >> (bits - 1U)) & 1ULL) ? (~x & m) : x;
                    uint32_t bl = bit_len(t);
                    v_set_lane(out, esz, i, (bl < bits - 1U) ? (bits - 1U - bl) : 0ULL);
                }
            }
            vregs[rd] = out; return true;
        }
        if (op >= 0x08U && op <= 0x0AU) {  // CMGT/CMGE/CMEQ/CMLE/CMLT #0
            for (uint32_t i = 0; i < n; ++i) {
                int64_t sx = sext(v_get_lane(a, esz, i), bits);
                bool ok = (op == 0x08U) ? (U ? (sx >= 0) : (sx > 0))
                        : (op == 0x09U) ? (U ? (sx <= 0) : (sx == 0))
                        : (!U && sx < 0);
                if (op == 0x0AU && U) return false;
                v_set_lane(out, esz, i, ok ? m : 0ULL);
            }
            vregs[rd] = out; return true;
        }
        if (op == 0x0BU) {  // ABS / NEG
            for (uint32_t i = 0; i < n; ++i) {
                int64_t sx = sext(v_get_lane(a, esz, i), bits);
                uint64_t r = U ? (0ULL - static_cast<uint64_t>(sx))
                               : static_cast<uint64_t>(sx < 0 ? (0ULL - static_cast<uint64_t>(sx)) : static_cast<uint64_t>(sx));
                v_set_lane(out, esz, i, r & m);
            }
            vregs[rd] = out; return true;
        }
        if (op == 0x12U && !U && esz <= 4U) {  // XTN / XTN2
            uint32_t s_esz = esz * 2U;
            uint32_t hn = 8U / esz;
            out = Q ? vregs[rd] : U128{0, 0};
            uint32_t base = Q ? hn : 0U;
            for (uint32_t i = 0; i < hn; ++i) v_set_lane(out, esz, base + i, v_get_lane(a, s_esz, i) & m);
            vregs[rd] = out; return true;
        }
        if ((op == 0x02U || op == 0x06U) && esz <= 4U) {  // SADDLP/UADDLP, SADALP/UADALP
            uint32_t d_esz = esz * 2U;
            uint32_t np = (Q ? 16U : 8U) / d_esz;
            uint64_t dm = v_mask_bits(d_esz * 8U);
            U128 cur = vregs[rd];
            for (uint32_t i = 0; i < np; ++i) {
                uint64_t x = v_get_lane(a, esz, i * 2U), y = v_get_lane(a, esz, i * 2U + 1U);
                uint64_t sum = U ? (x + y) : (static_cast<uint64_t>(sext(x, bits)) + static_cast<uint64_t>(sext(y, bits)));
                if (op == 0x06U) sum += v_get_lane(cur, d_esz, i);
                v_set_lane(out, d_esz, i, sum & dm);
            }
            vregs[rd] = out; return true;
        }
        if ((op == 0x14U || (op == 0x12U && U)) && esz <= 4U) {  // SQXTN/UQXTN, SQXTUN
            uint32_t s_esz = esz * 2U;
            uint32_t s_bits = s_esz * 8U;
            uint32_t hn = 8U / esz;
            out = Q ? vregs[rd] : U128{0, 0};
            uint32_t base = Q ? hn : 0U;
            for (uint32_t i = 0; i < hn; ++i) {
                uint64_t x = v_get_lane(a, s_esz, i);
                uint64_t r = 0;
                if (op == 0x12U) {  // SQXTUN
                    int64_t sx = sext(x, s_bits);
                    r = (sx < 0) ? 0ULL : ((uint64_t(sx) > m) ? m : uint64_t(sx));
                } else if (U) {  // UQXTN
                    r = (x > m) ? m : x;
                } else {  // SQXTN
                    int64_t sx = sext(x, s_bits);
                    int64_t hi = int64_t(v_mask_bits(bits - 1U)), lo = -hi - 1;
                    r = uint64_t((sx > hi) ? hi : (sx < lo) ? lo : sx) & m;
                }
                v_set_lane(out, esz, base + i, r);
            }
            vregs[rd] = out; return true;
        }
        return false;
    }

    // 8. AdvSIMD permute (UZP1, TRN1, ZIP1, UZP2, TRN2, ZIP2)
    if ((w & 0xBF208C00U) == 0x0E000800U) {
        uint32_t op = (w >> 12) & 7U;
        uint32_t esz = 1U << sz;
        uint32_t n = (Q ? 16U : 8U) / esz;
        if (n < 2U) return false;
        const U128& a = vregs[rn];
        const U128& b = vregs[rm];
        U128 out = {0, 0};
        uint32_t h = n / 2U;
        for (uint32_t i = 0; i < n; ++i) {
            uint64_t val = 0;
            switch (op) {
                case 1: val = (i < h) ? v_get_lane(a, esz, i * 2U) : v_get_lane(b, esz, (i - h) * 2U); break;
                case 2: val = (i & 1U) ? v_get_lane(b, esz, i - 1U) : v_get_lane(a, esz, i); break;
                case 3: val = (i & 1U) ? v_get_lane(b, esz, i / 2U) : v_get_lane(a, esz, i / 2U); break;
                case 5: val = (i < h) ? v_get_lane(a, esz, i * 2U + 1U) : v_get_lane(b, esz, (i - h) * 2U + 1U); break;
                case 6: val = (i & 1U) ? v_get_lane(b, esz, i) : v_get_lane(a, esz, i + 1U); break;
                case 7: val = (i & 1U) ? v_get_lane(b, esz, h + i / 2U) : v_get_lane(a, esz, h + i / 2U); break;
                default: return false;
            }
            v_set_lane(out, esz, i, val);
        }
        vregs[rd] = out;
        return true;
    }

    // 9. AdvSIMD EXT
    if ((w & 0xBFE08400U) == 0x2E000000U) {
        uint32_t imm4 = (w >> 11) & 0xFU;
        uint32_t n = Q ? 16U : 8U;
        if (!Q && imm4 >= 8U) return false;
        uint8_t src[32], dst[16] = {};
        v_to_bytes(vregs[rn], src);
        v_to_bytes(vregs[rm], src + 16);
        if (Q) {
            std::memcpy(dst, src + imm4, 16);
        } else {
            uint8_t s8[16];
            std::memcpy(s8, src, 8);
            std::memcpy(s8 + 8, src + 16, 8);
            std::memcpy(dst, s8 + imm4, n);
        }
        vregs[rd] = v_from_bytes(dst);
        return true;
    }

    // 10. AdvSIMD TBL / TBX
    if ((w & 0xBFE08C00U) == 0x0E000000U) {
        uint32_t len = (w >> 13) & 3U;
        uint32_t is_tbx = (w >> 12) & 1U;
        uint32_t lim = (len + 1U) * 16U;
        uint8_t tbl[64], idx[16], dst[16];
        for (uint32_t k = 0; k <= len; ++k) v_to_bytes(vregs[(rn + k) & 31U], tbl + k * 16U);
        v_to_bytes(vregs[rm], idx);
        v_to_bytes(vregs[rd], dst);
        uint32_t n = Q ? 16U : 8U;
        for (uint32_t i = 0; i < n; ++i) {
            if (idx[i] < lim) dst[i] = tbl[idx[i]];
            else if (!is_tbx) dst[i] = 0;
        }
        if (!Q) std::memset(dst + 8, 0, 8);
        vregs[rd] = v_from_bytes(dst);
        return true;
    }

    // 11. Floating-point <-> General-purpose FMOV
    if ((w & 0x5F20FC00U) == 0x1E200000U) {
        uint32_t sf = w >> 31, ftype = (w >> 22) & 3U, rmode = (w >> 19) & 3U, op = (w >> 16) & 7U;
        if (rmode == 0U && op == 6U) {  // FMOV Wd/Xd, Sn/Dn
            if (ftype == 0U && !sf) { w_reg(rd, vregs[rn].lo & M32, 0); return true; }
            if (ftype == 1U && sf)  { w_reg(rd, vregs[rn].lo, 1); return true; }
        } else if (rmode == 0U && op == 7U) {  // FMOV Sd/Dd, Wn/Xn
            if (ftype == 0U && !sf) { vregs[rd] = {r_reg(rn, 0), 0}; return true; }
            if (ftype == 1U && sf)  { vregs[rd] = {r_reg(rn, 1), 0}; return true; }
        } else if (rmode == 1U && op == 6U && sf && ftype == 2U) {  // FMOV Xd, Vn.D[1]
            w_reg(rd, vregs[rn].hi, 1); return true;
        } else if (rmode == 1U && op == 7U && sf && ftype == 2U) {  // FMOV Vd.D[1], Xn
            vregs[rd].hi = r_reg(rn, 1); return true;
        }
        return false;
    }

    // 12. Scalar FMOV Sd, Sn / Dd, Dn
    if ((w & 0xFF3FFC00U) == 0x1E204000U) {
        uint32_t ftype = (w >> 22) & 3U;
        if (ftype == 0U) { vregs[rd] = {vregs[rn].lo & M32, 0}; return true; }
        if (ftype == 1U) { vregs[rd] = {vregs[rn].lo, 0}; return true; }
        return false;
    }

    // 13. FEAT_DotProd: SDOT / UDOT (vector)
    if ((w & 0x9FE0FC00U) == 0x0E809400U) {
        uint32_t lanes = Q ? 4U : 2U;
        U128 res = vregs[rd];
        for (uint32_t i = 0; i < lanes; ++i) {
            uint64_t acc = v_get_lane(res, 4, i);
            for (uint32_t k = 0; k < 4U; ++k) {
                uint64_t a = v_get_lane(vregs[rn], 1, i * 4U + k);
                uint64_t b = v_get_lane(vregs[rm], 1, i * 4U + k);
                if (U) acc += a * b;
                else acc += static_cast<uint64_t>(sext(a, 8) * sext(b, 8));
            }
            v_set_lane(res, 4, i, acc & M32);
        }
        if (!Q) res.hi = 0;
        vregs[rd] = res;
        return true;
    }

    // 14. AdvSIMD three different (SADDL/UADDL, SADDW/UADDW, SSUBL/USUBL, SSUBW/USUBW,
    //     SABAL/UABAL, SABDL/UABDL, SMLAL/UMLAL, SMLSL/UMLSL, SMULL/UMULL, ADDHN/SUBHN, PMULL)
    if ((w & 0x9F200C00U) == 0x0E200000U) {
        uint32_t op = (w >> 12) & 0xFU;
        if (op == 0xEU && !U && (sz == 0U || sz == 3U)) {  // PMULL / PMULL2
            if (sz == 3U) {
                uint64_t x = Q ? vregs[rn].hi : vregs[rn].lo;
                uint64_t y = Q ? vregs[rm].hi : vregs[rm].lo;
                uint64_t hi = 0;
                uint64_t lo = v_pmull64(x, y, hi);
                vregs[rd] = {lo, hi};
            } else {
                uint32_t base = Q ? 8U : 0U;
                U128 out = {0, 0};
                for (uint32_t i = 0; i < 8U; ++i)
                    v_set_lane(out, 2, i, v_pmull8(uint8_t(v_get_lane(vregs[rn], 1, base + i)),
                                                   uint8_t(v_get_lane(vregs[rm], 1, base + i))));
                vregs[rd] = out;
            }
            return true;
        }
        if (sz > 2U) return false;
        uint32_t esz = 1U << sz, bits = esz * 8U;
        uint32_t d_esz = esz * 2U, d_bits = d_esz * 8U;
        uint32_t hn = 8U / esz, base = Q ? hn : 0U;
        uint64_t dm = v_mask_bits(d_bits), m = v_mask_bits(bits);
        const U128& a = vregs[rn];
        const U128& b = vregs[rm];
        U128 cur = vregs[rd];
        U128 out = {0, 0};

        if (op == 0x4U || op == 0x6U) {  // ADDHN / RADDHN / SUBHN / RSUBHN
            out = Q ? cur : U128{0, 0};
            uint64_t rnd = U ? (1ULL << (bits - 1U)) : 0ULL;
            for (uint32_t i = 0; i < hn; ++i) {
                uint64_t x = v_get_lane(a, d_esz, i), y = v_get_lane(b, d_esz, i);
                uint64_t r = (op == 0x4U) ? (x + y + rnd) : (x - y + rnd);
                v_set_lane(out, esz, base + i, (r >> bits) & m);
            }
            vregs[rd] = out;
            return true;
        }
        auto ext_v = [&](uint64_t v) -> uint64_t { return U ? v : static_cast<uint64_t>(sext(v, bits)); };
        for (uint32_t i = 0; i < hn; ++i) {
            uint64_t x = v_get_lane(a, esz, base + i), y = v_get_lane(b, esz, base + i);
            uint64_t r = 0;
            switch (op) {
                case 0x0: r = ext_v(x) + ext_v(y); break;  // SADDL / UADDL
                case 0x1: r = v_get_lane(a, d_esz, i) + ext_v(y); break;  // SADDW / UADDW
                case 0x2: r = ext_v(x) - ext_v(y); break;  // SSUBL / USUBL
                case 0x3: r = v_get_lane(a, d_esz, i) - ext_v(y); break;  // SSUBW / USUBW
                case 0x5: case 0x7: {  // SABAL/UABAL, SABDL/UABDL
                    uint64_t diff = U ? ((x >= y) ? (x - y) : (y - x))
                                      : static_cast<uint64_t>((sext(x, bits) >= sext(y, bits))
                                          ? (sext(x, bits) - sext(y, bits))
                                          : (sext(y, bits) - sext(x, bits)));
                    r = (op == 0x5U) ? (v_get_lane(cur, d_esz, i) + diff) : diff;
                    break;
                }
                case 0x8: r = v_get_lane(cur, d_esz, i) + ext_v(x) * ext_v(y); break;  // SMLAL / UMLAL
                case 0xA: r = v_get_lane(cur, d_esz, i) - ext_v(x) * ext_v(y); break;  // SMLSL / UMLSL
                case 0xC: r = ext_v(x) * ext_v(y); break;  // SMULL / UMULL
                default: return false;
            }
            v_set_lane(out, d_esz, i, r & dm);
        }
        vregs[rd] = out;
        return true;
    }

    // 15. AdvSIMD vector x indexed element (SDOT/UDOT, MLA/MLS, MUL, SMLAL/UMLAL, SMLSL/UMLSL, SMULL/UMULL)
    if ((w & 0x9F000400U) == 0x0F000000U) {
        uint32_t op = (w >> 12) & 0xFU;
        uint32_t L = (w >> 21) & 1U, M = (w >> 20) & 1U, H = (w >> 11) & 1U;
        if (op == 0xEU && sz == 2U) {  // SDOT / UDOT by element
            uint32_t vm = (M << 4) | rm;
            uint32_t idx = (H << 1) | L;
            uint32_t lanes = Q ? 4U : 2U;
            U128 res = vregs[rd];
            for (uint32_t i = 0; i < lanes; ++i) {
                uint64_t acc = v_get_lane(res, 4, i);
                for (uint32_t k = 0; k < 4U; ++k) {
                    uint64_t a = v_get_lane(vregs[rn], 1, i * 4U + k);
                    uint64_t b = v_get_lane(vregs[vm], 1, idx * 4U + k);
                    if (U) acc += a * b;
                    else acc += static_cast<uint64_t>(sext(a, 8) * sext(b, 8));
                }
                v_set_lane(res, 4, i, acc & M32);
            }
            if (!Q) res.hi = 0;
            vregs[rd] = res;
            return true;
        }
        if (sz != 1U && sz != 2U) return false;
        uint32_t esz = 1U << sz, bits = esz * 8U;
        uint32_t vm = (sz == 1U) ? rm : ((M << 4) | rm);
        uint32_t idx = (sz == 1U) ? ((H << 2) | (L << 1) | M) : ((H << 1) | L);
        uint64_t bval = v_get_lane(vregs[vm], esz, idx);
        uint64_t m = v_mask_bits(bits);
        U128 cur = vregs[rd];
        U128 out = {0, 0};
        if (op == 0x0U || (op == 0x8U && !U)) {  // MLA / MLS / MUL
            uint32_t n = (Q ? 16U : 8U) / esz;
            for (uint32_t i = 0; i < n; ++i) {
                uint64_t prod = v_get_lane(vregs[rn], esz, i) * bval;
                uint64_t r = (op == 0x8U) ? prod : (U ? (v_get_lane(cur, esz, i) - prod) : (v_get_lane(cur, esz, i) + prod));
                v_set_lane(out, esz, i, r & m);
            }
            vregs[rd] = out;
            return true;
        }
        if (op == 0x2U || op == 0x6U || op == 0xAU) {  // SMLAL/UMLAL, SMLSL/UMLSL, SMULL/UMULL
            uint32_t d_esz = esz * 2U, hn = 8U / esz, base = Q ? hn : 0U;
            uint64_t dm = v_mask_bits(d_esz * 8U);
            uint64_t eb = U ? bval : static_cast<uint64_t>(sext(bval, bits));
            for (uint32_t i = 0; i < hn; ++i) {
                uint64_t a = v_get_lane(vregs[rn], esz, base + i);
                uint64_t ea = U ? a : static_cast<uint64_t>(sext(a, bits));
                uint64_t prod = ea * eb;
                uint64_t r = (op == 0xAU) ? prod : ((op == 0x2U) ? (v_get_lane(cur, d_esz, i) + prod) : (v_get_lane(cur, d_esz, i) - prod));
                v_set_lane(out, d_esz, i, r & dm);
            }
            vregs[rd] = out;
            return true;
        }
        return false;
    }

    return false;
}

static inline uint32_t crc32_step(uint32_t crc, uint64_t val, uint32_t nb, uint32_t poly) {
    for (uint32_t i = 0; i < nb; ++i) {
        crc ^= static_cast<uint32_t>((val >> (i * 8U)) & 0xFFULL);
        for (int b = 0; b < 8; ++b)
            crc = (crc >> 1) ^ ((crc & 1U) ? poly : 0U);
    }
    return crc;
}

static bool exec_dp2_crc32(uint32_t w) {
    // DP2 (2-source): S=0, op=0x10..0x17 (CRC32B/H/W/X, CRC32CB/H/W/X)
    if ((w & 0x7FE0C000U) != 0x1AC04000U) return false;
    uint32_t sf = w >> 31;
    uint32_t op = (w >> 10) & 0x3FU;
    if (op < 0x10U || op > 0x17U) return false;
    uint32_t sz = op & 3U;
    if ((sz == 3U) != (sf != 0U)) return false;
    uint32_t nb = 1U << sz;
    uint32_t poly = (op & 4U) ? 0x82F63B78U : 0xEDB88320U;
    uint32_t rn = (w >> 5) & 0x1FU, rm = (w >> 16) & 0x1FU, rd = w & 0x1FU;
    uint32_t crc = crc32_step(static_cast<uint32_t>(r_reg(rn, false)), r_reg(rm, sz == 3U), nb, poly);
    w_reg(rd, crc, false);
    return true;
}

static inline float fp_u32_f32(uint32_t u) { float f; std::memcpy(&f, &u, 4); return f; }
static inline uint32_t fp_f32_u32(float f) { uint32_t u; std::memcpy(&u, &f, 4); return u; }
static inline double fp_u64_f64(uint64_t u) { double d; std::memcpy(&d, &u, 8); return d; }
static inline uint64_t fp_f64_u64(double d) { uint64_t u; std::memcpy(&u, &d, 8); return u; }

static inline float fp16_to_f32(uint16_t h) {
    uint32_t sign = (static_cast<uint32_t>(h) & 0x8000U) << 16;
    int32_t exp = static_cast<int32_t>((h >> 10) & 0x1FU);
    uint32_t mant = h & 0x3FFU;
    if (exp == 0x1F) {
        if (mant == 0U) return fp_u32_f32(sign | 0x7F800000U);
        return fp_u32_f32(sign | 0x7FC00000U | (mant << 13));
    }
    if (exp == 0) {
        if (mant == 0U) return fp_u32_f32(sign);
        exp = 1;
        while ((mant & 0x400U) == 0U) { mant <<= 1; --exp; }
        mant &= 0x3FFU;
    }
    return fp_u32_f32(sign | (static_cast<uint32_t>(exp + 112) << 23) | (mant << 13));
}

static inline uint16_t f32_to_fp16(float f) {
    uint32_t u = fp_f32_u32(f);
    uint32_t sign = (u >> 16) & 0x8000U;
    int32_t exp = static_cast<int32_t>((u >> 23) & 0xFFU) - 127 + 15;
    uint32_t mant = u & 0x7FFFFFU;
    if (((u >> 23) & 0xFFU) == 0xFFU) {
        if (mant == 0U) return static_cast<uint16_t>(sign | 0x7C00U);
        return static_cast<uint16_t>(sign | 0x7E00U | (mant >> 13));
    }
    if (exp >= 31) return static_cast<uint16_t>(sign | 0x7C00U);
    if (exp <= 0) {
        if (exp < -10) return static_cast<uint16_t>(sign);
        mant |= 0x800000U;
        uint32_t sh = static_cast<uint32_t>(14 - exp);
        uint32_t hm = mant >> sh;
        uint32_t rem = mant & ((1U << sh) - 1U);
        uint32_t half = 1U << (sh - 1U);
        if (rem > half || (rem == half && (hm & 1U))) ++hm;
        return static_cast<uint16_t>(sign | hm);
    }
    uint32_t hm = mant >> 13;
    uint32_t rem = mant & 0x1FFFU;
    if (rem > 0x1000U || (rem == 0x1000U && (hm & 1U))) {
        ++hm;
        if (hm == 0x400U) {
            hm = 0U;
            ++exp;
            if (exp >= 31) return static_cast<uint16_t>(sign | 0x7C00U);
        }
    }
    return static_cast<uint16_t>(sign | (static_cast<uint32_t>(exp) << 10) | hm);
}

static inline double fp_read_d(uint32_t rn, uint32_t ftype) {
    if (ftype == 0U) return static_cast<double>(fp_u32_f32(static_cast<uint32_t>(vregs[rn].lo)));
    if (ftype == 1U) return fp_u64_f64(vregs[rn].lo);
    return static_cast<double>(fp16_to_f32(static_cast<uint16_t>(vregs[rn].lo)));
}

static inline void fp_write_d(uint32_t rd, uint32_t ftype, double val) {
    if (ftype == 0U) vregs[rd] = { static_cast<uint64_t>(fp_f32_u32(static_cast<float>(val))), 0ULL };
    else if (ftype == 1U) vregs[rd] = { fp_f64_u64(val), 0ULL };
    else vregs[rd] = { static_cast<uint64_t>(f32_to_fp16(static_cast<float>(val))), 0ULL };
}

static inline uint64_t fp_read_raw(uint32_t rn, uint32_t ftype) {
    if (ftype == 0U) return vregs[rn].lo & 0xFFFFFFFFULL;
    if (ftype == 1U) return vregs[rn].lo;
    return vregs[rn].lo & 0xFFFFULL;
}

static inline void fp_write_raw(uint32_t rd, uint32_t ftype, uint64_t raw) {
    uint64_t m = (ftype == 0U) ? 0xFFFFFFFFULL : (ftype == 1U) ? M64 : 0xFFFFULL;
    vregs[rd] = { raw & m, 0ULL };
}

static inline uint64_t fp_expand_imm8(uint32_t imm8, uint32_t ftype) {
    uint64_t a = (imm8 >> 7) & 1ULL;
    uint64_t b = (imm8 >> 6) & 1ULL;
    uint64_t nb = b ^ 1ULL;
    uint64_t frac = imm8 & 0x3FULL;
    if (ftype == 0U) {
        uint64_t exp = (nb << 7) | (b ? 0x7CULL : 0ULL) | ((frac >> 4) & 3ULL);
        return (a << 31) | (exp << 23) | ((frac & 0xFULL) << 19);
    }
    if (ftype == 1U) {
        uint64_t exp = (nb << 10) | (b ? 0x3FCULL : 0ULL) | ((frac >> 4) & 3ULL);
        return (a << 63) | (exp << 52) | ((frac & 0xFULL) << 48);
    }
    uint64_t exp = (nb << 4) | (b ? 0x0CULL : 0ULL) | ((frac >> 4) & 3ULL);
    return (a << 15) | (exp << 10) | ((frac & 0xFULL) << 6);
}

static inline void fp_set_cmp_flags(double a, double b) {
    if (std::isnan(a) || std::isnan(b)) set_fp_nzcv(false, false, true, true);
    else if (a == b)                    set_fp_nzcv(false, true, true, false);
    else if (a < b)                     set_fp_nzcv(true, false, false, false);
    else                                set_fp_nzcv(false, false, true, false);
}

static inline double fp_round_mode(double x, uint32_t rmode) {
    switch (rmode) {
        case 0U: return std::nearbyint(x); // ties to even (default FE_TONEAREST)
        case 1U: return std::ceil(x);      // +inf
        case 2U: return std::floor(x);     // -inf
        case 3U: return std::trunc(x);     // toward 0
        default: return std::round(x);     // ties away (4)
    }
}

static inline uint64_t fp_to_int_sat(double x, bool sf, bool is_unsigned, uint32_t rmode) {
    if (std::isnan(x)) return 0ULL;
    double r = fp_round_mode(x, rmode);
    if (is_unsigned) {
        if (r <= 0.0) return 0ULL;
        if (sf) {
            if (r >= 18446744073709551616.0) return M64;
            return static_cast<uint64_t>(r);
        }
        if (r >= 4294967295.0) return 0xFFFFFFFFULL;
        return static_cast<uint64_t>(static_cast<uint32_t>(r));
    }
    if (sf) {
        if (r >= 9223372036854775808.0) return 0x7FFFFFFFFFFFFFFFULL;
        if (r <= -9223372036854775808.0) return 0x8000000000000000ULL;
        return static_cast<uint64_t>(static_cast<int64_t>(r));
    }
    if (r >= 2147483647.0) return 0x7FFFFFFFULL;
    if (r <= -2147483648.0) return 0x80000000ULL;
    return static_cast<uint64_t>(static_cast<uint32_t>(static_cast<int32_t>(r)));
}

static inline void fp_int_to_fp(uint32_t rd, uint32_t ftype, uint64_t raw, bool sf, bool is_unsigned, int fbits) {
    double d;
    if (is_unsigned) d = sf ? static_cast<double>(raw) : static_cast<double>(static_cast<uint32_t>(raw));
    else             d = sf ? static_cast<double>(static_cast<int64_t>(raw)) : static_cast<double>(static_cast<int32_t>(static_cast<uint32_t>(raw)));
    if (fbits != 0) d = std::ldexp(d, -fbits);
    if (ftype == 0U) {
        float f;
        if (is_unsigned) f = sf ? static_cast<float>(raw) : static_cast<float>(static_cast<uint32_t>(raw));
        else             f = sf ? static_cast<float>(static_cast<int64_t>(raw)) : static_cast<float>(static_cast<int32_t>(static_cast<uint32_t>(raw)));
        if (fbits != 0) f = std::ldexp(f, -fbits);
        vregs[rd] = { static_cast<uint64_t>(fp_f32_u32(f)), 0ULL };
    } else {
        fp_write_d(rd, ftype, d);
    }
}

static bool exec_scalar_fp(uint32_t w) {
    // All ARMv8 scalar FP encodings have bits[30:25] == 0b001111 (0x1E/0x1F/0x9E/0x9F)
    if ((w & 0x7E000000U) != 0x1E000000U) return false;
    uint32_t sf = w >> 31;
    uint32_t ftype = (w >> 22) & 3U;
    uint32_t rn = (w >> 5) & 0x1FU;
    uint32_t rm = (w >> 16) & 0x1FU;
    uint32_t rd = w & 0x1FU;

    // 1. FP data-processing (3-source): FMADD/FMSUB/FNMADD/FNMSUB (b24=1)
    if ((w & 0x01000000U) != 0U) {
        if (sf != 0U || ftype == 2U) return false;
        uint32_t op = (((w >> 21) & 1U) << 1) | ((w >> 15) & 1U);
        uint32_t ra = (w >> 10) & 0x1FU;
        if (ftype == 0U) {
            float a = fp_u32_f32(static_cast<uint32_t>(vregs[ra].lo));
            float n = fp_u32_f32(static_cast<uint32_t>(vregs[rn].lo));
            float m = fp_u32_f32(static_cast<uint32_t>(vregs[rm].lo));
            float r = (op == 0U) ? std::fma(n, m, a) :
                      (op == 1U) ? std::fma(-n, m, a) :
                      (op == 2U) ? std::fma(-n, m, -a) :
                                   std::fma(n, m, -a);
            vregs[rd] = { static_cast<uint64_t>(fp_f32_u32(r)), 0ULL };
        } else {
            double a = fp_read_d(ra, ftype), n = fp_read_d(rn, ftype), m = fp_read_d(rm, ftype);
            double r = (op == 0U) ? std::fma(n, m, a) :
                       (op == 1U) ? std::fma(-n, m, a) :
                       (op == 2U) ? std::fma(-n, m, -a) :
                                    std::fma(n, m, -a);
            fp_write_d(rd, ftype, r);
        }
        return true;
    }

    // 2. FP <-> fixed-point conversions (b24=0, b21=0)
    if ((w & 0x00200000U) == 0U) {
        if (ftype == 2U) return false;
        uint32_t rmode = (w >> 19) & 3U;
        uint32_t opcode = (w >> 16) & 7U;
        int fbits = 64 - static_cast<int>((w >> 10) & 0x3FU);
        if (rmode == 0U && (opcode == 2U || opcode == 3U)) {
            fp_int_to_fp(rd, ftype, r_reg(rn, sf != 0U), sf != 0U, opcode == 3U, fbits);
            return true;
        }
        if (rmode == 3U && (opcode == 0U || opcode == 1U)) {
            double x = std::ldexp(fp_read_d(rn, ftype), fbits);
            w_reg(rd, fp_to_int_sat(x, sf != 0U, opcode == 1U, 3U), sf != 0U);
            return true;
        }
        return false;
    }

    // Remaining groups have b24=0, b21=1
    // 3. FP <-> integer conversions & FMOV GP<->FP (bits[15:10] == 000000)
    if ((w & 0x0000FC00U) == 0x00000000U) {
        uint32_t rmode = (w >> 19) & 3U;
        uint32_t opcode = (w >> 16) & 7U;
        // FMOV Xd, Vn.D[1] / FMOV Vd.D[1], Xn
        if (sf == 1U && ftype == 2U && rmode == 1U) {
            if (opcode == 6U) { w_reg(rd, vregs[rn].hi, true); return true; }
            if (opcode == 7U) { vregs[rd].hi = r_reg(rn, true); return true; }
            return false;
        }
        if (ftype == 2U) return false;
        if (rmode == 0U && opcode == 6U) {
            w_reg(rd, fp_read_raw(rn, ftype), sf != 0U);
            return true;
        }
        if (rmode == 0U && opcode == 7U) {
            fp_write_raw(rd, ftype, r_reg(rn, sf != 0U));
            return true;
        }
        if (rmode == 0U && (opcode == 2U || opcode == 3U)) {
            fp_int_to_fp(rd, ftype, r_reg(rn, sf != 0U), sf != 0U, opcode == 3U, 0);
            return true;
        }
        if (rmode == 3U && opcode == 6U && sf == 0U && ftype == 1U) {
            // FJCVTZS Wd, Dn
            double d = fp_read_d(rn, 1U);
            if (!std::isfinite(d)) {
                w_reg(rd, 0ULL, false);
                set_fp_nzcv(false, false, false, false);
            } else {
                double t = std::trunc(d);
                double m = std::fmod(t, 4294967296.0);
                if (m < 0.0) m += 4294967296.0;
                bool exact = (t == d) && (d >= -2147483648.0 && d <= 2147483647.0) && !(d == 0.0 && std::signbit(d));
                w_reg(rd, static_cast<uint32_t>(m), false);
                set_fp_nzcv(false, exact, false, false);
            }
            return true;
        }
        if (opcode == 0U || opcode == 1U) {
            uint32_t rm_sel = rmode; // 0=N, 1=P, 2=M, 3=Z
            w_reg(rd, fp_to_int_sat(fp_read_d(rn, ftype), sf != 0U, opcode == 1U, rm_sel), sf != 0U);
            return true;
        }
        if (rmode == 0U && (opcode == 4U || opcode == 5U)) {
            // FCVTAS / FCVTAU (ties away from zero)
            w_reg(rd, fp_to_int_sat(fp_read_d(rn, ftype), sf != 0U, opcode == 5U, 4U), sf != 0U);
            return true;
        }
        return false;
    }

    if (sf != 0U || ftype == 2U) return false;

    // 4. FP immediate (bits[12:10] == 100)
    if ((w & 0x00001C00U) == 0x00001000U) {
        fp_write_raw(rd, ftype, fp_expand_imm8((w >> 13) & 0xFFU, ftype));
        return true;
    }

    // 5. FP compare (bits[15:10] == 001000)
    if ((w & 0x0000FC00U) == 0x00002000U && (w & 7U) == 0U) {
        uint32_t opc = (w >> 3) & 3U;
        double a = fp_read_d(rn, ftype);
        double b = (opc & 1U) ? 0.0 : fp_read_d(rm, ftype);
        fp_set_cmp_flags(a, b);
        return true;
    }

    // 6. FP conditional compare (bits[11:10] == 01)
    if ((w & 0x00000C00U) == 0x00000400U) {
        uint32_t cond = (w >> 12) & 0xFU;
        if (cond_ok(cond)) {
            fp_set_cmp_flags(fp_read_d(rn, ftype), fp_read_d(rm, ftype));
        } else {
            uint32_t nzcv = w & 0xFU;
            set_fp_nzcv((nzcv & 8U) != 0U, (nzcv & 4U) != 0U, (nzcv & 2U) != 0U, (nzcv & 1U) != 0U);
        }
        return true;
    }

    // 7. FP data-processing (2-source, bits[11:10] == 10)
    if ((w & 0x00000C00U) == 0x00000800U) {
        uint32_t op = (w >> 12) & 0xFU;
        if (ftype == 0U && op <= 3U) {
            float a = fp_u32_f32(static_cast<uint32_t>(vregs[rn].lo));
            float b = fp_u32_f32(static_cast<uint32_t>(vregs[rm].lo));
            float r = (op == 0U) ? (a * b) : (op == 1U) ? (a / b) : (op == 2U) ? (a + b) : (a - b);
            vregs[rd] = { static_cast<uint64_t>(fp_f32_u32(r)), 0ULL };
            return true;
        }
        double a = fp_read_d(rn, ftype), b = fp_read_d(rm, ftype), r = 0.0;
        switch (op) {
            case 0U: r = a * b; break;
            case 1U: r = a / b; break;
            case 2U: r = a + b; break;
            case 3U: r = a - b; break;
            case 4U: // FMAX
                if (std::isnan(a) || std::isnan(b)) r = std::isnan(a) ? a : b;
                else if (a == 0.0 && b == 0.0) r = (!std::signbit(a) || !std::signbit(b)) ? 0.0 : -0.0;
                else r = (a > b) ? a : b;
                break;
            case 5U: // FMIN
                if (std::isnan(a) || std::isnan(b)) r = std::isnan(a) ? a : b;
                else if (a == 0.0 && b == 0.0) r = (std::signbit(a) || std::signbit(b)) ? -0.0 : 0.0;
                else r = (a < b) ? a : b;
                break;
            case 6U: // FMAXNM
                if (std::isnan(a)) r = b;
                else if (std::isnan(b)) r = a;
                else if (a == 0.0 && b == 0.0) r = (!std::signbit(a) || !std::signbit(b)) ? 0.0 : -0.0;
                else r = (a > b) ? a : b;
                break;
            case 7U: // FMINNM
                if (std::isnan(a)) r = b;
                else if (std::isnan(b)) r = a;
                else if (a == 0.0 && b == 0.0) r = (std::signbit(a) || std::signbit(b)) ? -0.0 : 0.0;
                else r = (a < b) ? a : b;
                break;
            case 8U: // FNMUL
                r = (ftype == 0U) ? static_cast<double>(-(static_cast<float>(a) * static_cast<float>(b))) : -(a * b);
                break;
            default: return false;
        }
        fp_write_d(rd, ftype, r);
        return true;
    }

    // 8. FP conditional select (bits[11:10] == 11)
    if ((w & 0x00000C00U) == 0x00000C00U) {
        uint32_t cond = (w >> 12) & 0xFU;
        fp_write_raw(rd, ftype, fp_read_raw(cond_ok(cond) ? rn : rm, ftype));
        return true;
    }

    // 9. FP data-processing (1-source, bits[14:10] == 10000)
    if ((w & 0x00007C00U) == 0x00004000U) {
        uint32_t op = (w >> 15) & 0x3FU;
        uint64_t raw = fp_read_raw(rn, ftype);
        uint64_t sign_bit = (ftype == 0U) ? (1ULL << 31) : (ftype == 1U) ? (1ULL << 63) : (1ULL << 15);
        switch (op) {
            case 0U: fp_write_raw(rd, ftype, raw); return true;                 // FMOV
            case 1U: fp_write_raw(rd, ftype, raw & ~sign_bit); return true;     // FABS
            case 2U: fp_write_raw(rd, ftype, raw ^ sign_bit); return true;      // FNEG
            case 3U: fp_write_d(rd, ftype, std::sqrt(fp_read_d(rn, ftype))); return true; // FSQRT
            case 4U: fp_write_d(rd, 0U, fp_read_d(rn, ftype)); return true;     // FCVT -> S
            case 5U: fp_write_d(rd, 1U, fp_read_d(rn, ftype)); return true;     // FCVT -> D
            case 7U: fp_write_d(rd, 3U, fp_read_d(rn, ftype)); return true;     // FCVT -> H
            case 8U:  fp_write_d(rd, ftype, std::nearbyint(fp_read_d(rn, ftype))); return true; // FRINTN
            case 9U:  fp_write_d(rd, ftype, std::ceil(fp_read_d(rn, ftype))); return true;      // FRINTP
            case 10U: fp_write_d(rd, ftype, std::floor(fp_read_d(rn, ftype))); return true;     // FRINTM
            case 11U: fp_write_d(rd, ftype, std::trunc(fp_read_d(rn, ftype))); return true;     // FRINTZ
            case 12U: fp_write_d(rd, ftype, std::round(fp_read_d(rn, ftype))); return true;     // FRINTA
            case 14U: // FRINTX
            case 15U: // FRINTI
                fp_write_d(rd, ftype, std::nearbyint(fp_read_d(rn, ftype))); return true;
            case 16U: case 17U: { // FRINT32Z / FRINT32X
                double x = fp_read_d(rn, ftype);
                double r = (op == 16U) ? std::trunc(x) : std::nearbyint(x);
                if (!std::isfinite(r) || r >= 2147483648.0 || r < -2147483648.0) r = -2147483648.0;
                fp_write_d(rd, ftype, r);
                return true;
            }
            case 18U: case 19U: { // FRINT64Z / FRINT64X
                double x = fp_read_d(rn, ftype);
                double r = (op == 18U) ? std::trunc(x) : std::nearbyint(x);
                if (!std::isfinite(r) || r >= 9223372036854775808.0 || r < -9223372036854775808.0) r = -9223372036854775808.0;
                fp_write_d(rd, ftype, r);
                return true;
            }
            default: return false;
        }
    }
    return false;
}
