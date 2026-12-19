import re
import subprocess
from pathlib import Path

ROOT = Path(r"C:\Users\bento\Documents\AEoT")
cpp_path = ROOT / "virt_boot.cpp"
cpp = cpp_path.read_text(encoding="utf-8")

# Replace any existing aeot_step_once definition with a clean non-recursive step function
step_fn = r"""
static int aeot_step_once(std::string& stop_reason) {
#ifdef AEOT_WASM
    if (wasm_halted) { stop_reason = "halted"; return 1; }
    if (wasm_max_steps != 0 && steps >= wasm_max_steps) { stop_reason = "max_steps reached"; return 1; }
#endif
    if (!(daif & 0x80ULL) && sr_vals[SR(3,0,12,0,0)] != 0 && (timer_irq_pending() || uart_irq_pending())) {
        take_irq();
    }
    bool fetched = false;
    try {
        uint32_t w = fetch_insn(pc);
        fetched = true;
        uint64_t next_pc = (pc + 4ULL) & M64;
        hist[hist_pos] = {steps, pc, w};
        hist_pos = (hist_pos + 1) % 20;
        if (hist_cnt < 20) ++hist_cnt;
        ++steps;
        bool wfi_hit = false;

        uint32_t top4 = (w >> 25) & 0xFU;
        if (w == 0xD503201FU) {
            // NOP
        } else if (top4 == 0b1010U || top4 == 0b1011U) {
            if ((w & 0x7C000000U) == 0x14000000U) { // B / BL
                uint64_t target = (pc + (static_cast<uint64_t>(sext(w & 0x3FFFFFFU, 26)) << 2)) & M64;
                if (w & 0x80000000U) regs[30] = next_pc;
                next_pc = target;
            } else if ((w & 0xFF000010U) == 0x54000000U) { // B.cond
                if (cond_ok(w & 0xFU)) {
                    next_pc = (pc + (static_cast<uint64_t>(sext((w >> 5) & 0x7FFFFU, 19)) << 2)) & M64;
                }
            } else if ((w & 0x7E000000U) == 0x34000000U) { // CBZ / CBNZ
                uint32_t sf = (w >> 31) & 1U;
                uint64_t v = r_reg(w & 0x1FU, sf);
                uint32_t nz = (w >> 24) & 1U;
                bool cond = nz ? (v != 0) : (v == 0);
                if (cond) {
                    next_pc = (pc + (static_cast<uint64_t>(sext((w >> 5) & 0x7FFFFU, 19)) << 2)) & M64;
                }
            } else if ((w & 0x7E000000U) == 0x36000000U) { // TBZ / TBNZ
                uint32_t bit = (((w >> 31) & 1U) << 5) | ((w >> 19) & 0x1FU);
                uint64_t v = (r_reg(w & 0x1FU, 1) >> bit) & 1ULL;
                uint32_t nz = (w >> 24) & 1U;
                if (v == nz) {
                    next_pc = (pc + (static_cast<uint64_t>(sext((w >> 5) & 0x3FFFU, 14)) << 2)) & M64;
                }
            } else if ((w & 0xFFFFFC1FU) == 0xD61F0000U) { // BR
                next_pc = r_reg((w >> 5) & 0x1FU, 1);
            } else if ((w & 0xFFFFFC1FU) == 0xD63F0000U) { // BLR
                uint64_t tgt = r_reg((w >> 5) & 0x1FU, 1);
                regs[30] = next_pc;
                next_pc = tgt;
            } else if ((w & 0xFFFFFC1FU) == 0xD65F0000U) { // RET
                next_pc = r_reg((w >> 5) & 0x1FU, 1);
            } else if (w == 0xD69F03E0U) { // ERET
                next_pc = sr_vals[SR(3, 0, 4, 0, 1)];
                uint64_t spsr = sr_vals[SR(3, 0, 4, 0, 0)];
                fn = (spsr >> 31) & 1U;
                fz = (spsr >> 30) & 1U;
                fc = (spsr >> 29) & 1U;
                fv = (spsr >> 28) & 1U;
                daif = spsr & 0x3C0ULL;
                cur_el = (spsr >> 2) & 3U;
                spsel = spsr & 1U;
            } else if ((w & 0xFFC00000U) == 0xD5000000U) { // SYS / MRS / MSR / HINT / BAR
                uint32_t L = (w >> 21) & 1U;
                uint32_t op0 = (w >> 19) & 3U;
                uint32_t op1 = (w >> 16) & 7U;
                uint32_t crn = (w >> 12) & 0xFU;
                uint32_t crm = (w >> 8) & 0xFU;
                uint32_t op2 = (w >> 5) & 7U;
                uint32_t rt = w & 0x1FU;
                if (op0 == 2U || op0 == 3U) {
                    uint32_t key = SR(op0, op1, crn, crm, op2);
                    if (L) {
                        uint64_t val = 0;
                        if (key == SR(3, 0, 4, 2, 0)) val = spsel;
                        else if (key == SR(3, 0, 4, 2, 2)) val = (static_cast<uint64_t>(cur_el) << 2);
                        else if (key == SR(3, 3, 4, 2, 1)) val = daif;
                        else if (key == SR(3, 3, 4, 2, 0)) val = (uint64_t(fn) << 31) | (uint64_t(fz) << 30) | (uint64_t(fc) << 29) | (uint64_t(fv) << 28);
                        else if (key == SR(3, 0, 4, 1, 0)) val = sp_el0;
                        else if (key == SR(3, 3, 14, 0, 2) || key == SR(3, 3, 14, 0, 1)) val = cntvct();
                        else val = sr_vals[key];
                        w_reg(rt, val, 1);
                    } else {
                        uint64_t val = r_reg(rt, 1);
                        if (key == SR(3, 0, 4, 2, 0)) spsel = val & 1ULL;
                        else if (key == SR(3, 3, 4, 2, 1)) daif = val & 0x3C0ULL;
                        else if (key == SR(3, 3, 4, 2, 0)) {
                            fn = (val >> 31) & 1U;
                            fz = (val >> 30) & 1U;
                            fc = (val >> 29) & 1U;
                            fv = (val >> 28) & 1U;
                        } else if (key == SR(3, 0, 4, 1, 0)) sp_el0 = val;
                        else {
                            sr_vals[key] = val;
                            sr_known[key] = true;
                            if (key == SR(3, 0, 1, 0, 0)) {
                                bool new_mmu = (val & 1ULL) != 0;
                                if (new_mmu != mmu_on) {
                                    mmu_on = new_mmu;
                                    tlb_flush();
                                }
                            } else if (key == SR(3, 0, 2, 0, 0) || key == SR(3, 0, 2, 0, 1) || key == SR(3, 0, 2, 0, 2)) {
                                tlb_flush();
                            }
                        }
                    }
                } else if (op0 == 1U) {
                    if (L == 0 && crn == 8U) {
                        tlb_flush();
                    } else if (L == 0 && crn == 7U && op1 == 3U && crm == 4U && op2 == 1U) {
                        uint64_t base = r_reg(rt, 1) & ~63ULL;
                        for (uint64_t off = 0; off < 64; off += 8) mem_write(base + off, 0, 8);
                    } else if (L != 0) {
                        w_reg(rt, 0, 1);
                    }
                } else if (op0 == 0U && crn == 2U && op1 == 3U && rt == 31U) {
                    if (crm == 0U && op2 == 3U) wfi_hit = true;
                } else if (op0 == 0U && crn == 3U && op1 == 3U) {
                    if (op2 == 2U) { excl_addr = M64; excl_valid = false; }
                } else if (op0 == 0U && crn == 4U && L == 0) {
                    if (op1 == 0U && op2 == 5U) spsel = crm & 1U;
                    else if (op1 == 3U && op2 == 6U) daif |= static_cast<uint64_t>(crm & 0xFU) << 6;
                    else if (op1 == 3U && op2 == 7U) daif &= ~(static_cast<uint64_t>(crm & 0xFU) << 6);
                }
            } else if ((w & 0xFFE0FC00U) == 0xD4000000U) {
                uint32_t op = (w >> 21) & 3U;
                uint32_t ll = w & 3U;
                if (op == 0U && ll == 2U) { // HVC (PSCI)
                    uint64_t fn_id = regs[0];
                    if (fn_id == 0x84000000ULL) regs[0] = 0x00010000ULL;
                    else if (fn_id == 0x8400000AULL) regs[0] = 0xFFFFFFFFULL;
                    else if (fn_id == 0x84000008ULL || fn_id == 0x84000009ULL) {
                        stop_reason = (fn_id == 0x84000008ULL) ? "PSCI OFF" : "PSCI RESET";
                        return 1;
                    } else regs[0] = M64;
                } else if (op == 0U && ll == 1U) { // SVC
                    uint64_t vbar = sr_vals[SR(3, 0, 12, 0, 0)];
                    if (vbar == 0) {
                        stop_reason = "SVC with VBAR=0";
                        return 1;
                    }
                    uint64_t imm16 = (w >> 5) & 0xFFFFULL;
                    take_exception(0x0ULL, (0x15ULL << 26) | imm16, 0, false, next_pc);
                    pc = next_pc;
                    if (wfi_hit) {
                        if (++wfi_streak >= 16) { stop_reason = "WFI idle halt"; return 1; }
                    } else wfi_streak = 0;
                    return 0;
                } else {
                    char buf[96];
                    std::snprintf(buf, sizeof(buf), "Exception insn 0x%08X", w);
                    throw std::runtime_error(buf);
                }
            }
        } else if (top4 == 0b1000U || top4 == 0b1001U) { // DP immediate
            uint32_t sf = (w >> 31) & 1U;
            uint32_t bits = sf ? 64U : 32U;
            uint64_t mask = sf ? M64 : M32;
            uint32_t rd = w & 0x1FU;
            uint32_t rn = (w >> 5) & 0x1FU;
            if ((w & 0x1F000000U) == 0x10000000U) { // ADR / ADRP
                int64_t imm = sext((((w >> 5) & 0x7FFFFU) << 2) | ((w >> 29) & 3U), 21);
                uint64_t val = sf ? static_cast<uint64_t>((static_cast<int64_t>(pc & ~0xFFFULL)) + (imm << 12))
                                  : static_cast<uint64_t>(static_cast<int64_t>(pc) + imm);
                w_reg(rd, val, 1);
            } else if ((w & 0x1F000000U) == 0x11000000U) { // ADD/ADDS/SUB/SUBS (imm)
                uint32_t op = (w >> 30) & 1U;
                uint32_t s = (w >> 29) & 1U;
                uint64_t imm = static_cast<uint64_t>((w >> 10) & 0xFFFU) << (((w >> 22) & 1U) ? 12 : 0);
                uint64_t rn_v = r_reg(rn, sf, true);
                uint64_t res = add_carry(rn_v, op ? ((~imm) & mask) : imm, op, bits, s != 0);
                w_reg(rd, res, sf, s == 0);
            } else if ((w & 0x1F800000U) == 0x12000000U) { // Logical (imm)
                uint32_t opc = (w >> 29) & 3U;
                uint64_t imm = 0, tm = 0;
                decode_bit_masks((w >> 22) & 1U, (w >> 10) & 0x3FU, (w >> 16) & 0x3FU, bits, imm, tm);
                uint64_t rn_v = r_reg(rn, sf, false);
                uint64_t res = 0;
                if (opc == 0U) res = rn_v & imm;
                else if (opc == 1U) res = rn_v | imm;
                else if (opc == 2U) res = rn_v ^ imm;
                else {
                    res = rn_v & imm;
                    fn = (res >> (bits - 1)) & 1U;
                    fz = (res == 0) ? 1U : 0U;
                    fc = fv = 0U;
                }
                w_reg(rd, res, sf, opc != 3U);
            } else if ((w & 0x1F800000U) == 0x12800000U) { // MOVN / MOVZ / MOVK
                uint32_t opc = (w >> 29) & 3U;
                uint32_t sh = ((w >> 21) & 3U) * 16U;
                uint64_t imm16 = (w >> 5) & 0xFFFFULL;
                uint64_t res = 0;
                if (opc == 0U) res = (~(imm16 << sh)) & mask;
                else if (opc == 2U) res = (imm16 << sh) & mask;
                else if (opc == 3U) res = (r_reg(rd, sf, false) & ~(0xFFFFULL << sh)) | (imm16 << sh);
                w_reg(rd, res, sf, false);
            } else if ((w & 0x1F800000U) == 0x13000000U) { // SBFM / BFM / UBFM
                uint32_t opc = (w >> 29) & 3U;
                uint32_t immr = (w >> 16) & 0x3FU;
                uint32_t imms = (w >> 10) & 0x3FU;
                uint64_t src = r_reg(rn, sf, false);
                uint64_t wmask = 0, tmask = 0;
                decode_bit_masks((w >> 22) & 1U, imms, immr, bits, wmask, tmask);
                uint64_t src_r = ror_bits(src, immr & (bits - 1U), bits);
                uint64_t res = 0;
                if (opc == 0U) {
                    uint64_t top_b = (src >> (imms & (bits - 1U))) & 1ULL;
                    uint64_t top_m = top_b ? mask : 0ULL;
                    res = (top_m & ~tmask) | (src_r & wmask & tmask);
                } else if (opc == 1U) {
                    uint64_t dst = r_reg(rd, sf, false);
                    uint64_t bot = (dst & ~wmask) | (src_r & wmask);
                    res = (dst & ~tmask) | (bot & tmask);
                } else if (opc == 2U) {
                    res = (src_r & wmask) & tmask;
                }
                w_reg(rd, res, sf, false);
            } else if ((w & 0x1F800000U) == 0x13800000U) { // EXTR
                uint32_t imms = (w >> 10) & 0x3FU;
                uint64_t rn_v = r_reg(rn, sf, false);
                uint64_t rm_v = r_reg((w >> 16) & 0x1FU, sf, false);
                uint64_t res = (imms == 0U) ? rm_v : (((rn_v << (64U - imms)) | (rm_v >> imms)) & mask);
                w_reg(rd, res, sf, false);
            }
        } else if (top4 == 0b0101U || top4 == 0b1101U) { // DP register
            uint32_t sf = (w >> 31) & 1U;
            uint32_t bits = sf ? 64U : 32U;
            uint64_t mask = sf ? M64 : M32;
            uint32_t rd = w & 0x1FU;
            uint32_t rn = (w >> 5) & 0x1FU;
            uint32_t rm = (w >> 16) & 0x1FU;
            if ((w & 0x1F000000U) == 0x0A000000U) { // Logical (shifted reg)
                uint32_t opc = (w >> 29) & 3U;
                uint64_t op1 = r_reg(rn, sf);
                uint64_t op2 = shift_val(r_reg(rm, sf), (w >> 22) & 3U, (w >> 10) & 0x3FU, bits);
                if ((w >> 21) & 1U) op2 = (~op2) & mask;
                uint64_t res = 0;
                if (opc == 0U) res = op1 & op2;
                else if (opc == 1U) res = op1 | op2;
                else if (opc == 2U) res = op1 ^ op2;
                else {
                    res = op1 & op2;
                    fn = (res >> (bits - 1)) & 1U;
                    fz = (res == 0) ? 1U : 0U;
                    fc = fv = 0U;
                }
                w_reg(rd, res, sf);
            } else if ((w & 0x1F200000U) == 0x0B000000U) { // Add/Sub (shifted reg)
                uint32_t op = (w >> 30) & 1U;
                uint32_t s = (w >> 29) & 1U;
                uint64_t op1 = r_reg(rn, sf);
                uint64_t op2 = shift_val(r_reg(rm, sf), (w >> 22) & 3U, (w >> 10) & 0x3FU, bits);
                w_reg(rd, add_carry(op1, op ? ((~op2) & mask) : op2, op, bits, s != 0), sf);
            } else if ((w & 0x1F200000U) == 0x0B200000U) { // Add/Sub (extended reg)
                uint32_t op = (w >> 30) & 1U;
                uint32_t s = (w >> 29) & 1U;
                uint64_t op1 = r_reg(rn, sf, true);
                uint64_t op2 = extend_val(r_reg(rm, 1), (w >> 13) & 7U, (w >> 10) & 7U, bits);
                w_reg(rd, add_carry(op1, op ? ((~op2) & mask) : op2, op, bits, s != 0), sf, s == 0);
            } else if ((w & 0x1FE00000U) == 0x1A000000U) { // ADC / SBC
                uint32_t op = (w >> 30) & 1U;
                uint32_t s = (w >> 29) & 1U;
                uint64_t op1 = r_reg(rn, sf);
                uint64_t op2 = r_reg(rm, sf);
                w_reg(rd, add_carry(op1, op ? ((~op2) & mask) : op2, fc, bits, s != 0), sf);
            } else if ((w & 0x1FE00400U) == 0x1A400000U) { // CCMN / CCMP
                uint32_t op = (w >> 30) & 1U;
                uint32_t cond = (w >> 12) & 0xFU;
                uint32_t nzcv = w & 0xFU;
                if (cond_ok(cond)) {
                    uint64_t op1 = r_reg(rn, sf);
                    uint64_t op2 = ((w >> 11) & 1U) ? static_cast<uint64_t>(rm) : r_reg(rm, sf);
                    add_carry(op1, op ? ((~op2) & mask) : op2, op, bits, true);
                } else {
                    fn = (nzcv >> 3) & 1U; fz = (nzcv >> 2) & 1U; fc = (nzcv >> 1) & 1U; fv = nzcv & 1U;
                }
            } else if ((w & 0x1FE00000U) == 0x1A800000U) { // Conditional select
                uint32_t op = (w >> 30) & 1U;
                uint32_t op2_c = (w >> 10) & 3U;
                uint32_t cond = (w >> 12) & 0xFU;
                uint64_t res = 0;
                if (cond_ok(cond)) res = r_reg(rn, sf);
                else {
                    uint64_t v = r_reg(rm, sf);
                    if (op == 0 && op2_c == 0) res = v;
                    else if (op == 0 && op2_c == 1) res = (v + 1ULL) & mask;
                    else if (op == 1 && op2_c == 0) res = (~v) & mask;
                    else res = (0ULL - v) & mask;
                }
                w_reg(rd, res, sf);
            } else if ((w & 0x1FE00000U) == 0x1AC00000U) { // 1-src / 2-src
                uint32_t opcode = (w >> 10) & 0x3FU;
                uint64_t a = r_reg(rn, sf);
                uint64_t res = 0;
                if ((w >> 30) & 1U) {
                    if (opcode == 0U) {
                        for (uint32_t b_i = 0; b_i < bits; ++b_i) if ((a >> b_i) & 1ULL) res |= 1ULL << (bits - 1U - b_i);
                    } else if (opcode == 1U) {
                        for (uint32_t i = 0; i < bits; i += 16) {
                            uint64_t h = (a >> i) & 0xFFFFULL;
                            res |= (((h & 0xFFULL) << 8) | (h >> 8)) << i;
                        }
                    } else if (opcode == 2U) {
                        if (sf) {
                            uint32_t lo = static_cast<uint32_t>(a & M32), hi = static_cast<uint32_t>(a >> 32);
                            lo = ((lo & 0xFFU) << 24) | ((lo & 0xFF00U) << 8) | ((lo & 0xFF0000U) >> 8) | ((lo >> 24) & 0xFFU);
                            hi = ((hi & 0xFFU) << 24) | ((hi & 0xFF00U) << 8) | ((hi & 0xFF0000U) >> 8) | ((hi >> 24) & 0xFFU);
                            res = (static_cast<uint64_t>(hi) << 32) | lo;
                        } else {
                            uint32_t v32 = static_cast<uint32_t>(a & M32);
                            res = ((v32 & 0xFFU) << 24) | ((v32 & 0xFF00U) << 8) | ((v32 & 0xFF0000U) >> 8) | ((v32 >> 24) & 0xFFU);
                        }
                    } else if (opcode == 3U) {
                        for (int b_i = 0; b_i < 8; ++b_i) res |= ((a >> (b_i * 8)) & 0xFFULL) << ((7 - b_i) * 8);
                    } else if (opcode == 4U) {
                        res = bits - bit_len(a & mask);
                    } else if (opcode == 5U) {
                        uint64_t sign = (a >> (bits - 1U)) & 1ULL;
                        uint64_t x = sign ? ((~a) & mask) : a;
                        uint32_t bl = bit_len(x);
                        res = (bl >= bits) ? 0ULL : static_cast<uint64_t>(bits - 1U - bl);
                    }
                } else {
                    uint64_t b = r_reg(rm, sf);
                    if (opcode == 2U) res = b ? (a / b) : 0ULL;
                    else if (opcode == 3U) {
                        if (b == 0ULL) res = 0ULL;
                        else {
                            int64_t sa = sext(a, bits), sb = sext(b, bits);
                            res = static_cast<uint64_t>(sa / sb) & mask;
                        }
                    } else if (opcode == 8U) res = (a << (b & (bits - 1U))) & mask;
                    else if (opcode == 9U) res = (a & mask) >> (b & (bits - 1U));
                    else if (opcode == 10U) res = static_cast<uint64_t>(sext(a, bits) >> (b & (bits - 1U))) & mask;
                    else if (opcode == 11U) res = ror_bits(a, static_cast<uint32_t>(b & (bits - 1U)), bits);
                }
                w_reg(rd, res, sf);
            } else if ((w & 0x1F000000U) == 0x1B000000U) { // 3-source multiply/add/sub
                uint32_t op31 = (w >> 21) & 7U;
                uint32_t o0 = (w >> 15) & 1U;
                uint32_t ra = (w >> 10) & 0x1FU;
                uint64_t a = r_reg(rn, sf), b = r_reg(rm, sf), c = r_reg(ra, sf);
                uint64_t res = 0;
                if (op31 == 0U) res = o0 ? (c - a * b) : (c + a * b);
                else if (op31 == 1U) {
                    int64_t p = sext(a & M32, 32) * sext(b & M32, 32);
                    res = static_cast<uint64_t>(static_cast<int64_t>(r_reg(ra, 1)) + (o0 ? -p : p));
                } else if (op31 == 2U) res = mulhi_s64(a, b);
                else if (op31 == 5U) {
                    uint64_t p = (a & M32) * (b & M32);
                    res = o0 ? (r_reg(ra, 1) - p) : (r_reg(ra, 1) + p);
                } else if (op31 == 6U) res = mulhi_u64(a, b);
                w_reg(rd, res, (op31 == 1U || op31 == 2U || op31 == 5U || op31 == 6U) ? 1U : sf);
            }
        } else if ((top4 & 0b0101U) == 0b0100U) { // Loads & Stores
            uint32_t rt = w & 0x1FU;
            uint32_t rn = (w >> 5) & 0x1FU;
            if ((w & 0x3B000000U) == 0x18000000U) { // Literal load
                uint32_t opc = (w >> 30) & 3U;
                uint32_t is_v = (w >> 26) & 1U;
                uint64_t addr = (pc + (static_cast<uint64_t>(sext((w >> 5) & 0x7FFFFU, 19)) << 2)) & M64;
                if (is_v) {
                    uint32_t nb = 4U << opc;
                    vregs[rt] = {mem_read(addr, std::min<uint32_t>(nb, 8U)), (nb > 8U) ? mem_read((addr + 8ULL) & M64, 8U) : 0ULL};
                } else if (opc == 2U) w_reg(rt, static_cast<uint64_t>(sext(mem_read(addr, 4U), 32)), 1);
                else if (opc != 3U) {
                    uint32_t nb = (opc == 0U) ? 4U : 8U;
                    w_reg(rt, mem_read(addr, nb), opc == 1U);
                }
            } else if ((w & 0x3A000000U) == 0x28000000U) { // Load/Store pair
                uint32_t opc = (w >> 30) & 3U;
                uint32_t is_v = (w >> 26) & 1U;
                uint32_t mode = (w >> 23) & 3U;
                uint32_t is_ld = (w >> 22) & 1U;
                uint32_t rt2 = (w >> 10) & 0x1FU;
                int64_t imm7 = sext((w >> 15) & 0x7FU, 7);
                uint32_t nb = is_v ? (4U << opc) : ((opc & 2U) ? 8U : 4U);
                uint64_t off = static_cast<uint64_t>(imm7 * static_cast<int64_t>(nb));
                uint64_t base = r_reg(rn, 1, true);
                uint64_t addr = (mode == 1U) ? base : ((base + off) & M64);
                if (is_ld) {
                    uint64_t v1 = mem_read(addr, std::min<uint32_t>(nb, 8U));
                    uint64_t v2 = mem_read((addr + nb) & M64, std::min<uint32_t>(nb, 8U));
                    if (is_v) {
                        vregs[rt] = {v1, 0};
                        vregs[rt2] = {v2, 0};
                    } else if (opc == 1U) {
                        w_reg(rt, static_cast<uint64_t>(sext(v1, 32)), 1);
                        w_reg(rt2, static_cast<uint64_t>(sext(v2, 32)), 1);
                    } else {
                        w_reg(rt, v1, opc == 2U);
                        w_reg(rt2, v2, opc == 2U);
                    }
                } else {
                    if (is_v) {
                        mem_write(addr, vregs[rt].lo, std::min<uint32_t>(nb, 8U));
                        mem_write((addr + nb) & M64, vregs[rt2].lo, std::min<uint32_t>(nb, 8U));
                    } else {
                        mem_write(addr, r_reg(rt, opc == 2U), nb);
                        mem_write((addr + nb) & M64, r_reg(rt2, opc == 2U), nb);
                    }
                }
                if (mode == 1U || mode == 3U) w_reg(rn, (base + off) & M64, 1, true);
            } else if ((w & 0x3F000000U) == 0x08000000U) { // Exclusive / ordered
                uint32_t sz = (w >> 30) & 3U;
                uint32_t nb = 1U << sz;
                uint32_t o2 = (w >> 23) & 1U;
                uint32_t is_ld = (w >> 22) & 1U;
                uint32_t o1 = (w >> 21) & 1U;
                uint32_t rs = (w >> 16) & 0x1FU;
                uint64_t addr = r_reg(rn, 1, true);
                if (o1 == 0U && o2 == 0U) {
                    if (is_ld) { excl_addr = addr; excl_valid = true; w_reg(rt, mem_read(addr, nb), sz == 3U); }
                    else {
                        if (excl_valid && excl_addr == addr) { mem_write(addr, r_reg(rt, sz == 3U), nb); w_reg(rs, 0, 0); }
                        else w_reg(rs, 1, 0);
                        excl_valid = false;
                    }
                } else if (o1 == 0U && o2 == 1U) {
                    if (rs == 31U && is_ld) w_reg(rt, mem_read(addr, nb), sz == 3U);
                    else if (rs == 31U && !is_ld) mem_write(addr, r_reg(rt, sz == 3U), nb);
                    else if (is_ld) { excl_addr = addr; excl_valid = true; w_reg(rt, mem_read(addr, nb), sz == 3U); }
                    else {
                        if (excl_valid && excl_addr == addr) { mem_write(addr, r_reg(rt, sz == 3U), nb); w_reg(rs, 0, 0); }
                        else w_reg(rs, 1, 0);
                        excl_valid = false;
                    }
                }
            } else if ((w & 0x3B000000U) == 0x39000000U) { // Unsigned offset
                uint32_t sz = (w >> 30) & 3U;
                uint32_t is_v = (w >> 26) & 1U;
                uint32_t opc = (w >> 22) & 3U;
                uint32_t nb = (is_v && sz == 0U && opc >= 2U) ? 16U : (1U << sz);
                bool is_ld = (is_v && sz == 0U && opc >= 2U) ? ((opc & 1U) == 1U) : (opc != 0U);
                uint64_t off = static_cast<uint64_t>(((w >> 10) & 0xFFFU) * nb);
                uint64_t addr = (r_reg(rn, 1, true) + off) & M64;
                if (is_v) {
                    if (is_ld) vregs[rt] = {mem_read(addr, std::min<uint32_t>(nb, 8U)), (nb > 8U) ? mem_read((addr + 8ULL) & M64, 8U) : 0ULL};
                    else {
                        mem_write(addr, vregs[rt].lo, std::min<uint32_t>(nb, 8U));
                        if (nb > 8U) mem_write((addr + 8ULL) & M64, vregs[rt].hi, 8U);
                    }
                } else if (opc == 0U) mem_write(addr, r_reg(rt, sz == 3U), nb);
                else if (opc == 1U) w_reg(rt, mem_read(addr, nb), sz == 3U);
                else if (!(sz == 3U && opc == 2U)) w_reg(rt, static_cast<uint64_t>(sext(mem_read(addr, nb), nb * 8U)), opc == 2U);
            } else if ((w & 0x3B200000U) == 0x38000000U || (w & 0x3B200C00U) == 0x38200800U) { // Unscaled / reg offset
                uint32_t sz = (w >> 30) & 3U;
                uint32_t is_v = (w >> 26) & 1U;
                uint32_t opc = (w >> 22) & 3U;
                uint32_t nb = (is_v && sz == 0U && opc >= 2U) ? 16U : (1U << sz);
                bool is_ld = (is_v && sz == 0U && opc >= 2U) ? ((opc & 1U) == 1U) : (opc != 0U);
                uint32_t scale = (is_v && sz == 0U && opc >= 2U) ? 4U : sz;
                uint64_t base = r_reg(rn, 1, true);
                bool wb = false;
                int64_t imm9 = 0;
                uint64_t addr = 0;
                if ((w >> 21) & 1U) {
                    uint64_t off = extend_val(r_reg((w >> 16) & 0x1FU, 1), (w >> 13) & 7U, ((w >> 12) & 1U) ? scale : 0U, 64);
                    addr = (base + off) & M64;
                } else {
                    uint32_t mode = (w >> 10) & 3U;
                    imm9 = sext((w >> 12) & 0x1FFU, 9);
                    if (mode == 1U) { addr = base; wb = true; }
                    else { addr = static_cast<uint64_t>(static_cast<int64_t>(base) + imm9) & M64; if (mode == 3U) wb = true; }
                }
                if (is_v) {
                    if (is_ld) vregs[rt] = {mem_read(addr, std::min<uint32_t>(nb, 8U)), (nb > 8U) ? mem_read((addr + 8ULL) & M64, 8U) : 0ULL};
                    else {
                        mem_write(addr, vregs[rt].lo, std::min<uint32_t>(nb, 8U));
                        if (nb > 8U) mem_write((addr + 8ULL) & M64, vregs[rt].hi, 8U);
                    }
                } else if (opc == 0U) mem_write(addr, r_reg(rt, sz == 3U), nb);
                else if (opc == 1U) w_reg(rt, mem_read(addr, nb), sz == 3U);
                else if (!(sz == 3U && opc == 2U)) w_reg(rt, static_cast<uint64_t>(sext(mem_read(addr, nb), nb * 8U)), opc == 2U);
                if (wb) w_reg(rn, static_cast<uint64_t>(static_cast<int64_t>(base) + imm9) & M64, 1, true);
            }
        }

        if (wfi_hit) {
            if (++wfi_streak >= 16U) { stop_reason = "WFI idle halt"; return 1; }
        } else {
            wfi_streak = 0U;
        }
        pc = next_pc;
        return 0;
    } catch (const MmuFault& mf) {
        if (!fetched) ++steps;
        if (sr_vals[SR(3, 0, 12, 0, 0)] == 0) {
            stop_reason = "MMU fault with VBAR=0";
            return 1;
        }
        uint64_t ec = mf.is_exec ? (cur_el == 0 ? 0x20ULL : 0x21ULL)
                                 : (cur_el == 0 ? 0x24ULL : 0x25ULL);
        uint64_t iss = mf.fsc | (mf.is_write ? (1ULL << 6) : 0ULL);
        take_exception(0x0ULL, (ec << 26) | (1ULL << 25) | iss, mf.va, true, pc);
        return 0;
    } catch (const std::exception& e) {
        stop_reason = std::string("ERROR: ") + e.what();
        return 1;
    }
}
"""

cpp, n_sub = re.subn(r"static int aeot_step_once\(std::string& stop_reason\)\s*\{.*?\n\}\n", step_fn + "\n", cpp, flags=re.S)
assert n_sub == 1, f"Expected 1 aeot_step_once replacement, got {n_sub}"

# Make sure aeot_init sets initial sysregs/regs/pc so Wasm boot matches main()
init_fn = """void aeot_init(uint64_t max_steps) {
    ram.assign(static_cast<size_t>(RAM_SIZE), 0);
    std::memset(uart_regs, 0, sizeof(uart_regs));
    std::memset(gicd_regs, 0, sizeof(gicd_regs));
    std::memset(gicc_regs, 0, sizeof(gicc_regs));
    std::memset(sr_vals, 0, sizeof(sr_vals));
    std::memset(sr_known, 0, sizeof(sr_known));
    std::memset(regs, 0, sizeof(regs));
    std::memset(vregs, 0, sizeof(vregs));
    uart_rx_fifo.clear();
    wasm_tx_buf.clear();
    uart_ris = 0; uart_imsc = 0; uart_irq_active = false;
    gicd_isenabler0 = 0; uart_bytes = 0; steps = 0;
    sp_el0 = 0; sp_el1 = 0; spsel = 1; cur_el = 1;
    fn = fz = fc = fv = 0; daif = 0x3C0ULL; mmu_on = false;
    excl_addr = M64; excl_valid = false; wfi_streak = 0;
    hist_pos = 0; hist_cnt = 0; pc = RAM_BASE;
    init_sysreg(SR(3,0,0,0,0), 0x411FD070ULL);
    init_sysreg(SR(3,0,0,0,5), 0x80000000ULL);
    init_sysreg(SR(3,0,0,4,0), 0x11ULL);
    init_sysreg(SR(3,0,0,7,0), 0x0F000022ULL);
    init_sysreg(SR(3,0,1,0,0), 0x30D00800ULL);
    init_sysreg(SR(3,0,1,0,2), 0x00300000ULL);
    init_sysreg(SR(3,3,0,0,1), 0x84448004ULL);
    init_sysreg(SR(3,3,0,0,7), 0x00000010ULL);
    init_sysreg(SR(3,3,14,0,0), 24000000ULL);
    gicd_regs[0x004 / 4] = 0x00000001U;
    gicc_regs[0x0FC / 4] = 0x0200043BU;
    regs[0] = DTB_ADDR;
    aeot_t0 = std::chrono::steady_clock::now();
    wasm_max_steps = max_steps;
    wasm_halted = false;
    wasm_last_reason.clear();
}"""

cpp, n_init = re.subn(r"void aeot_init\(uint64_t max_steps\)\s*\{.*?\n\}", init_fn, cpp, flags=re.S)
assert n_init == 1, f"Expected 1 aeot_init replacement, got {n_init}"

cpp_path.write_text(cpp, encoding="utf-8")
print("[+] Wrote non-recursive aeot_step_once() and initialized aeot_init()")

cmd = (
    r'call C:\Users\bento\Documents\emsdk\emsdk_env.bat && '
    r'em++ -O3 -std=c++17 -sMODULARIZE=1 -sEXPORT_NAME=createAEoTCore '
    r'-sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=335544320 '
    r'-sEXPORTED_RUNTIME_METHODS=ccall,cwrap,HEAPU8 '
    r'-sEXPORTED_FUNCTIONS=_aeot_init,_aeot_load_blob,_aeot_uart_push,_aeot_uart_pop,_aeot_step,_aeot_steps,_aeot_ram_ptr,_aeot_ram_size,_malloc,_free '
    r'-DAEOT_WASM virt_boot.cpp -o aeot_core.js'
)
res = subprocess.run(["cmd.exe", "/c", cmd], cwd=str(ROOT), text=True, capture_output=True)
print(res.stdout)
if res.stderr:
    print(res.stderr)
print("Return code:", res.returncode)
