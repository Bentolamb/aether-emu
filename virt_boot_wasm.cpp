#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#ifdef _WIN32
#include <conio.h>
#endif
#include <fstream>
#include <stdexcept>
#include <string>
#include <limits>
#include <vector>

static const char* IMAGE_PATH =
    R"(C:\Users\bento\Downloads\Pixel_Tablet_Image_(tangorpro)\tangorpro\tangorpro-files\aeot_extracted\virt\Image)";
static const char* DTB_PATH =
    R"(C:\Users\bento\Downloads\Pixel_Tablet_Image_(tangorpro)\tangorpro\tangorpro-files\aeot_extracted\virt\aeot_virt.dtb)";

static constexpr uint64_t RAM_BASE = 0x40000000ULL;
static constexpr uint64_t RAM_DEFAULT_SIZE = 0x10000000ULL;  // 256 MB
static uint64_t ram_size = RAM_DEFAULT_SIZE;
static uint64_t ram_end  = RAM_BASE + RAM_DEFAULT_SIZE;
static constexpr uint64_t DTB_ADDR = 0x48000000ULL;

static constexpr uint64_t GICD_BASE = 0x08000000ULL, GICD_END = 0x08010000ULL;
static constexpr uint64_t GICC_BASE = 0x08010000ULL, GICC_END = 0x08020000ULL;
static constexpr uint64_t UART_BASE = 0x09000000ULL, UART_END = 0x09001000ULL;

static constexpr uint64_t M32 = 0xFFFFFFFFULL;
static constexpr uint64_t M64 = 0xFFFFFFFFFFFFFFFFULL;

static constexpr uint32_t SR(uint32_t op0, uint32_t op1, uint32_t crn, uint32_t crm, uint32_t op2) {
    return (op0 << 14) | (op1 << 11) | (crn << 7) | (crm << 3) | op2;
}

static inline int64_t sext(uint64_t v, uint32_t bits) {
    uint64_t s = 1ULL << (bits - 1);
    return static_cast<int64_t>((v & (s - 1)) - (v & s));
}

static inline uint64_t ror_bits(uint64_t v, uint32_t r, uint32_t bits) {
    uint64_t mask = (bits == 64) ? M64 : ((1ULL << bits) - 1ULL);
    v &= mask;
    r %= bits;
    if (r == 0) return v;
    return ((v >> r) | (v << (bits - r))) & mask;
}

static inline uint32_t bit_len(uint64_t v) {
    uint32_t n = 0;
    while (v) { v >>= 1; ++n; }
    return n;
}

static inline uint64_t mulhi_u64(uint64_t a, uint64_t b) {
    uint64_t a0 = a & M32, a1 = a >> 32;
    uint64_t b0 = b & M32, b1 = b >> 32;
    uint64_t p00 = a0 * b0, p01 = a0 * b1, p10 = a1 * b0, p11 = a1 * b1;
    uint64_t mid = (p00 >> 32) + (p01 & M32) + (p10 & M32);
    return p11 + (p01 >> 32) + (p10 >> 32) + (mid >> 32);
}

static inline uint64_t mulhi_s64(uint64_t a, uint64_t b) {
    uint64_t hi = mulhi_u64(a, b);
    if (a >> 63) hi -= b;
    if (b >> 63) hi -= a;
    return hi;
}

static inline void decode_bit_masks(uint32_t N, uint32_t imms, uint32_t immr, uint32_t bits,
                                    uint64_t& wmask, uint64_t& tmask) {
    uint32_t val = (N << 6) | ((~imms) & 0x3FU);
    int ln = -1;
    for (int i = 6; i >= 0; --i) {
        if ((val >> i) & 1U) { ln = i; break; }
    }
    if (ln < 1) { wmask = 0; tmask = 0; return; }
    uint32_t levels = (1U << ln) - 1U;
    uint32_t s = imms & levels;
    uint32_t r = immr & levels;
    uint32_t esize = 1U << ln;
    uint64_t welem = (s + 1U >= 64U) ? M64 : ((1ULL << (s + 1U)) - 1ULL);
    uint64_t wpat = ror_bits(welem, r, esize);
    uint32_t diff = (s - r) & levels;
    uint64_t tpat = (diff + 1U >= 64U) ? M64 : ((1ULL << (diff + 1U)) - 1ULL);
    wmask = 0; tmask = 0;
    for (uint32_t sh = 0; sh < bits; sh += esize) {
        wmask |= wpat << sh;
        tmask |= tpat << sh;
    }
    uint64_t mask = (bits == 64) ? M64 : ((1ULL << bits) - 1ULL);
    wmask &= mask;
    tmask &= mask;
}

struct U128 { uint64_t lo, hi; };
struct TlbEntry { uint64_t page, pa_base, gen; uint8_t ap, pxn, uxn, lvl; };
struct HistItem { uint64_t s, pc; uint32_t w; };

static std::vector<uint8_t> ram;
static uint64_t regs[34] = {};  // x0-x30; 31-33 are scratch slots for dec.h
static U128 vregs[32] = {};
struct MmuFault { uint64_t va; bool is_exec, is_write; uint32_t fsc; };
static uint64_t sp_el0 = 0, sp_el1 = 0, spsel = 1;
static uint32_t cur_el = 1;
static uint32_t fault_logged = 0, svc_logged = 0;
static bool el0_entered = false;
static uint64_t pc = RAM_BASE;
static uint32_t fn = 0, fz = 0, fc = 0, fv = 0;
static uint64_t daif = 0x3C0;

static uint64_t sr_vals[65536] = {};
static bool sr_known[65536] = {};
static bool sr_logged[65536] = {};

static uint32_t uart_regs[1024] = {};
static uint32_t gicd_regs[0x10000 / 4] = {};
static uint32_t gicc_regs[0x10000 / 4] = {};
static uint32_t gicd_isenabler0 = 0;

static uint64_t cntv_ctl = 0, cntv_cval = 0, timer_skip = 0;
static bool timer_active = false;

static constexpr size_t TLB_SIZE = 16384;
static TlbEntry tlb[TLB_SIZE] = {};
static uint64_t tlb_gen = 1;
// One-entry instruction fetch cache. key = page address | current EL << 2 (bits 0-1 stay, so a misaligned pc never hits).
static uint64_t fetch_key = M64, fetch_gen = 0;
static const uint8_t* fetch_host = nullptr;
static bool mmu_on = false;
static uint64_t excl_addr = M64;
static bool excl_valid = false;

static uint64_t steps = 0;
static uint64_t uart_bytes = 0;
static std::vector<uint8_t> wasm_tx_buf;
static bool saw_el0 = false;

static std::deque<uint8_t> uart_rx_fifo;
static uint32_t uart_ris = 0, uart_imsc = 0;
static bool uart_irq_active = false;
static bool uart_gic_enabled = false; // GICD_ISENABLER1 bit 1 (INTID 33)
static constexpr uint32_t UART_INTID = 33U;

static inline bool uart_irq_pending() {
    return uart_gic_enabled && !uart_irq_active && ((uart_ris & uart_imsc) != 0U);
}

static inline void uart_poll_stdin() {
#ifdef _WIN32
    while (_kbhit()) {
        int ch = _getch();
        if (ch == 0x1D) { // Ctrl+] to quit
            std::printf("\n[AEoT] Exiting on Ctrl+]\n");
            std::exit(0);
        }
        if (ch == 0 || ch == 0xE0) { (void)_getch(); continue; }
        if (ch == 13) ch = 10;
        uart_rx_fifo.push_back(static_cast<uint8_t>(ch));
        uart_ris |= 0x10U; // RXIS
    }
#endif
}
static uint32_t wfi_streak = 0;
static HistItem hist[20] = {};
static size_t hist_pos = 0;
static uint64_t hist_cnt = 0;

static uint64_t cntvct_jitter_acc = 0;
static uint64_t cntvct_rng_state = 0x9E3779B97F4A7C15ULL;
// Guest clock: one 24 MHz tick per 2 instructions, so the guest sees a 48 MIPS CPU. A slower guest clock (more
// instructions per tick) gives Android's timeouts more work time: at 6 MIPS netd gave up on iptables and restarted forever.
#ifndef AEOT_STEPS_PER_TICK
#define AEOT_STEPS_PER_TICK 2ULL
#endif
// Side-effect free counter used for internal timer comparisons (evaluated every step).
static inline uint64_t cntvct_raw() { return steps / AEOT_STEPS_PER_TICK + timer_skip + cntvct_jitter_acc; }
// Guest-visible counter read: adds a little jitter (entropy for crng) per guest read only.
static inline uint64_t cntvct() {
    uint64_t x = cntvct_rng_state;
    x ^= x >> 12; x ^= x << 25; x ^= x >> 27;
    cntvct_rng_state = x;
    cntvct_jitter_acc += ((x * 0x2545F4914F6CDD1DULL) >> 58) & 0x3FULL;
    return steps / AEOT_STEPS_PER_TICK + timer_skip + cntvct_jitter_acc;
}
static inline bool timer_line() { return (cntv_ctl & 1ULL) && !(cntv_ctl & 2ULL) && (cntvct_raw() >= cntv_cval); }
static inline uint64_t cntv_ctl_read() {
    return (cntv_ctl & 3ULL) | (((cntv_ctl & 1ULL) && cntvct_raw() >= cntv_cval) ? 4ULL : 0ULL);
}
static inline bool timer_irq_enabled() {
    return (gicd_isenabler0 & (1U << 27)) && (gicd_regs[0] & 1U) && (gicc_regs[0] & 1U);
}
static inline bool timer_irq_pending() {
    return !timer_active && timer_line() && timer_irq_enabled();
}

static inline void tlb_flush() {
    if (++tlb_gen == 0) { std::memset(tlb, 0, sizeof(tlb)); tlb_gen = 1; }
}

static inline uint64_t get_sp() { return spsel ? sp_el1 : sp_el0; }
static inline void set_sp(uint64_t v) { if (spsel) sp_el1 = v; else sp_el0 = v; }

static inline uint64_t r_reg(uint32_t i, uint32_t sf, bool use_sp = false) {
    uint64_t v = (i == 31) ? (use_sp ? get_sp() : 0ULL) : regs[i];
    return sf ? v : (v & M32);
}

static inline void w_reg(uint32_t i, uint64_t val, uint32_t sf, bool use_sp = false) {
    if (i == 31) {
        if (use_sp) set_sp(val);
    } else {
        regs[i] = sf ? val : (val & M32);
    }
}

static inline bool cond_ok(uint32_t c) {
    if (c >= 14) return true;
    bool res;
    switch (c >> 1) {
        case 0: res = (fz == 1); break;
        case 1: res = (fc == 1); break;
        case 2: res = (fn == 1); break;
        case 3: res = (fv == 1); break;
        case 4: res = (fc == 1 && fz == 0); break;
        case 5: res = (fn == fv); break;
        default: res = (fz == 0 && fn == fv); break;
    }
    return (c & 1) ? !res : res;
}

static inline uint64_t add_carry(uint64_t a, uint64_t b, uint32_t cin, uint32_t bits, bool set_flags) {
    uint64_t mask = (bits == 64) ? M64 : ((1ULL << bits) - 1ULL);
    uint64_t ua = a & mask, ub = b & mask;
    uint64_t s1 = (ua + ub) & mask;
    uint64_t res = (s1 + cin) & mask;
    if (set_flags) {
        uint64_t sign = 1ULL << (bits - 1);
        fn = (res & sign) ? 1 : 0;
        fz = (res == 0) ? 1 : 0;
        fc = ((s1 < ua) || (cin && (s1 == mask))) ? 1 : 0;
        fv = ((~(ua ^ ub)) & (ua ^ res) & sign) ? 1 : 0;
    }
    return res;
}

static inline uint64_t shift_val(uint64_t val, uint32_t stype, uint32_t amt, uint32_t bits) {
    uint64_t mask = (bits == 64) ? M64 : ((1ULL << bits) - 1ULL);
    uint64_t v = val & mask;
    if (amt == 0) return v;
    if (stype == 0) return (amt < bits) ? ((v << amt) & mask) : 0ULL;
    if (stype == 1) return (amt < bits) ? (v >> amt) : 0ULL;
    if (stype == 2) {
        uint32_t a = (amt >= bits) ? (bits - 1) : amt;
        uint64_t sign = 1ULL << (bits - 1);
        uint64_t fill = (v & sign) ? (~0ULL << (bits - a)) : 0ULL;
        return ((v >> a) | fill) & mask;
    }
    return ror_bits(v, amt, bits);
}

static inline uint64_t extend_val(uint64_t val, uint32_t opt, uint32_t sh, uint32_t bits) {
    uint64_t v;
    switch (opt) {
        case 0: v = val & 0xFFULL; break;
        case 1: v = val & 0xFFFFULL; break;
        case 2: v = val & M32; break;
        case 3: v = val; break;
        case 4: v = static_cast<uint64_t>(sext(val & 0xFFULL, 8)); break;
        case 5: v = static_cast<uint64_t>(sext(val & 0xFFFFULL, 16)); break;
        case 6: v = static_cast<uint64_t>(sext(val & M32, 32)); break;
        default: v = val; break;
    }
    uint64_t mask = (bits == 64) ? M64 : ((1ULL << bits) - 1ULL);
    return (v << sh) & mask;
}

static inline uint64_t read_small(const uint8_t* p, uint32_t nb) {
    switch (nb) {
        case 1: return *p;
        case 2: { uint16_t v; std::memcpy(&v, p, 2); return v; }
        case 4: { uint32_t v; std::memcpy(&v, p, 4); return v; }
        case 8: { uint64_t v; std::memcpy(&v, p, 8); return v; }
        default: { uint64_t v = 0; std::memcpy(&v, p, nb); return v; }
    }
}

static inline void write_small(uint8_t* p, uint64_t val, uint32_t nb) {
    switch (nb) {
        case 1: *p = static_cast<uint8_t>(val); return;
        case 2: { uint16_t v = static_cast<uint16_t>(val); std::memcpy(p, &v, 2); return; }
        case 4: { uint32_t v = static_cast<uint32_t>(val); std::memcpy(p, &v, 4); return; }
        case 8: { uint64_t v = val; std::memcpy(p, &v, 8); return; }
        default: std::memcpy(p, &val, nb); return;
    }
}

static inline uint64_t read_pa_u64(uint64_t pa) {
    if (pa >= RAM_BASE && pa < ram_end && (ram_end - pa) >= 8) {
        uint64_t v;
        std::memcpy(&v, ram.data() + (pa - RAM_BASE), 8);
        return v;
    }
    return 0;
}

static inline bool check_perm(uint8_t ap, uint8_t pxn, uint8_t uxn,
                              uint32_t eff_el, bool is_exec, bool is_write) {
    bool el0_ok = (ap == 1 || ap == 3);
    bool wr_ok  = (ap == 0 || ap == 1);
    if (eff_el == 0) {
        if (!el0_ok) return false;
        if (is_exec && uxn) return false;
        if (is_write && !wr_ok) return false;
        return true;
    }
    if (is_exec && (pxn || el0_ok)) return false;
    if (is_write && !wr_ok) return false;
    return true;
}

static __attribute__((noinline)) uint64_t translate_slow(uint64_t va, bool is_exec, bool is_write,
                                                        uint32_t eff_el, uint64_t page) {
    TlbEntry& e = tlb[page & (TLB_SIZE - 1)];
    uint64_t tcr = sr_vals[SR(3, 0, 2, 0, 2)];
    uint64_t tb;
    uint32_t tsz;
    if ((va >> 55) & 1ULL) {
        if ((tcr >> 23) & 1ULL) throw MmuFault{va, is_exec, is_write, 0x04};
        tb = sr_vals[SR(3, 0, 2, 0, 1)] & 0x0000FFFFFFFFF000ULL;
        tsz = static_cast<uint32_t>((tcr >> 16) & 0x3FULL);
    } else {
        if ((tcr >> 7) & 1ULL) throw MmuFault{va, is_exec, is_write, 0x04};
        tb = sr_vals[SR(3, 0, 2, 0, 0)] & 0x0000FFFFFFFFF000ULL;
        tsz = static_cast<uint32_t>(tcr & 0x3FULL);
    }
    uint32_t va_bits = 64 - tsz;
    int start_lvl = (va_bits > 39) ? 0 : (va_bits > 30) ? 1 : (va_bits > 21) ? 2 : 3;
    uint64_t table = tb;
    uint8_t ap_ro = 0, ap_noel0 = 0, pxn_t = 0, uxn_t = 0;
    for (int lvl = start_lvl; lvl < 4; ++lvl) {
        uint32_t sh = static_cast<uint32_t>(39 - 9 * lvl);
        uint64_t idx = (va >> sh) & 0x1FFULL;
        uint64_t desc = read_pa_u64(table + idx * 8);
        uint64_t dtype = desc & 3ULL;
        if (dtype == 0 || dtype == 2)
            throw MmuFault{va, is_exec, is_write, static_cast<uint32_t>(0x04 + lvl)};
        if (lvl < 3 && dtype == 3) {
            ap_ro    |= static_cast<uint8_t>((desc >> 62) & 1ULL);
            ap_noel0 |= static_cast<uint8_t>((desc >> 61) & 1ULL);
            pxn_t    |= static_cast<uint8_t>((desc >> 59) & 1ULL);
            uxn_t    |= static_cast<uint8_t>((desc >> 60) & 1ULL);
            table = desc & 0x0000FFFFFFFFF000ULL;
            continue;
        }
        bool is_leaf = (lvl == 3 && dtype == 3) || ((lvl == 1 || lvl == 2) && dtype == 1);
        if (!is_leaf) throw std::runtime_error("MMU bad descriptor");
        if (!((desc >> 10) & 1ULL))  // AF == 0
            throw MmuFault{va, is_exec, is_write, static_cast<uint32_t>(0x08 + lvl)};
        uint8_t ap = static_cast<uint8_t>((desc >> 6) & 3ULL);
        if (ap_ro) ap |= 2U;
        if (ap_noel0) ap &= static_cast<uint8_t>(~1U);
        uint8_t pxn = static_cast<uint8_t>(((desc >> 53) & 1ULL) | pxn_t);
        uint8_t uxn = static_cast<uint8_t>(((desc >> 54) & 1ULL) | uxn_t);
        uint64_t pa;
        if (lvl == 3) {
            pa = (desc & 0x0000FFFFFFFFF000ULL) | (va & 0xFFFULL);
        } else {
            uint64_t mask = (1ULL << sh) - 1ULL;
            pa = ((desc & 0x0000FFFFFFFFF000ULL) & ~mask) | (va & mask);
        }
        e = {page, pa & ~0xFFFULL, tlb_gen, ap, pxn, uxn, static_cast<uint8_t>(lvl)};
        if (!check_perm(ap, pxn, uxn, eff_el, is_exec, is_write))
            throw MmuFault{va, is_exec, is_write, static_cast<uint32_t>(0x0C + lvl)};
        return pa;
    }
    throw MmuFault{va, is_exec, is_write, 0x07};
}


static inline __attribute__((always_inline)) uint64_t translate(uint64_t va, bool is_exec, bool is_write, uint32_t eff_el = cur_el) {
    if (__builtin_expect(!mmu_on, 0)) return va;
    uint64_t page = va >> 12;
    TlbEntry& e = tlb[page & (TLB_SIZE - 1)];
    if (__builtin_expect(e.gen == tlb_gen && e.page == page, 1)) {
        if (__builtin_expect(!check_perm(e.ap, e.pxn, e.uxn, eff_el, is_exec, is_write), 0))
            throw MmuFault{va, is_exec, is_write, static_cast<uint32_t>(0x0C + e.lvl)};
        return e.pa_base | (va & 0xFFFULL);
    }
    return translate_slow(va, is_exec, is_write, eff_el, page);
}

static inline uint32_t pl011_id(uint64_t off) {
    switch (off) {
        case 0xFE0: return 0x11; case 0xFE4: return 0x10;
        case 0xFE8: return 0x14; case 0xFEC: return 0x00;
        case 0xFF0: return 0x0D; case 0xFF4: return 0xF0;
        case 0xFF8: return 0x05; case 0xFFC: return 0xB1;
        default: return 0;
    }
}

#include "virtio_gpu.h"

static uint64_t mem_read(uint64_t va, uint32_t nb, uint32_t eff_el = cur_el) {
    if (nb > 8U) nb = 8U;
    if (((va & 0xFFFULL) + nb) > 0x1000ULL && nb > 1U) {
        uint32_t lo = static_cast<uint32_t>(0x1000ULL - (va & 0xFFFULL));
        uint32_t hi = nb - lo;
        uint64_t pa1 = translate(va, false, false, eff_el);
        uint64_t pa2 = translate((va + lo) & M64, false, false, eff_el);
        if (pa1 >= RAM_BASE && pa1 < ram_end && (ram_end - pa1) >= lo &&
            pa2 >= RAM_BASE && pa2 < ram_end && (ram_end - pa2) >= hi) {
            uint64_t vlo = read_small(ram.data() + (pa1 - RAM_BASE), lo);
            uint64_t vhi = read_small(ram.data() + (pa2 - RAM_BASE), hi);
            return vlo | (vhi << (lo * 8U));
        }
        uint64_t v = 0;
        for (uint32_t i = 0; i < nb; ++i)
            v |= (mem_read((va + i) & M64, 1U, eff_el) & 0xFFULL) << (i * 8U);
        return v;
    }
    uint64_t pa = translate(va, false, false, eff_el);
    if (pa >= RAM_BASE && pa < ram_end && (ram_end - pa) >= nb) {
        return read_small(ram.data() + (pa - RAM_BASE), nb);
    }
    if (pa >= vgpu::BASE && pa < vgpu::END) return vgpu::read(pa - vgpu::BASE);
    if (pa >= UART_BASE && pa < UART_END) {
        uint64_t off = pa - UART_BASE;
        if (off == 0x000) { // DR
            if (uart_rx_fifo.empty()) return 0;
            uint8_t b = uart_rx_fifo.front();
            uart_rx_fifo.pop_front();
            if (uart_rx_fifo.empty()) uart_ris &= ~0x50U;
            return b;
        }
        if (off == 0x018) { // FR: TXFE (0x80) | RXFE (0x10 when empty)
            bool empty = uart_rx_fifo.empty();
            return empty ? 0x90U : 0x80U;
        }
        if (off == 0x038) return uart_imsc;
        if (off == 0x03C) return uart_ris;
        if (off == 0x040) return uart_ris & uart_imsc;
        if (off >= 0xFE0 && off <= 0xFFC) return pl011_id(off);
        return uart_regs[(off >> 2) & 1023];
    }
    if (pa >= GICD_BASE && pa < GICD_END) {
        uint64_t off = pa - GICD_BASE;
        if (off == 0x100 || off == 0x180) return gicd_isenabler0;
        return gicd_regs[(off >> 2) & 0x3FFF];
    }
    if (pa >= GICC_BASE && pa < GICC_END) {
        uint64_t off = pa - GICC_BASE;
        if (off == 0x00C) {  // GICC_IAR
            if (timer_irq_pending()) { timer_active = true; return 27; }
            if (uart_irq_pending()) {
                uart_irq_active = true;
                return UART_INTID;
            }
            if (vgpu::irq_pending()) { vgpu::irq_active = true; return vgpu::INTID; }
            return 0x3FF;
        }
        return gicc_regs[(off >> 2) & 0x3FFF];
    }
    return 0;
}

static void mem_write(uint64_t va, uint64_t val, uint32_t nb, uint32_t eff_el = cur_el) {
    if (nb > 8U) nb = 8U;
    if (((va & 0xFFFULL) + nb) > 0x1000ULL && nb > 1U) {
        uint32_t lo = static_cast<uint32_t>(0x1000ULL - (va & 0xFFFULL));
        uint32_t hi = nb - lo;
        uint64_t pa1 = translate(va, false, true, eff_el);
        uint64_t pa2 = translate((va + lo) & M64, false, true, eff_el);
        if (pa1 >= RAM_BASE && pa1 < ram_end && (ram_end - pa1) >= lo &&
            pa2 >= RAM_BASE && pa2 < ram_end && (ram_end - pa2) >= hi) {
            write_small(ram.data() + (pa1 - RAM_BASE), val, lo);
            write_small(ram.data() + (pa2 - RAM_BASE), val >> (lo * 8U), hi);
            return;
        }
        for (uint32_t i = 0; i < nb; ++i)
            mem_write((va + i) & M64, (val >> (i * 8U)) & 0xFFULL, 1U, eff_el);
        return;
    }
    uint64_t pa = translate(va, false, true, eff_el);
    if (pa >= RAM_BASE && pa < ram_end && (ram_end - pa) >= nb) {
        write_small(ram.data() + (pa - RAM_BASE), val, nb);
        return;
    }
    if (pa >= vgpu::BASE && pa < vgpu::END) { vgpu::write(pa - vgpu::BASE, static_cast<uint32_t>(val)); return; }
    if (pa >= UART_BASE && pa < UART_END) {
        uint64_t off = pa - UART_BASE;
        if (off == 0x000) {
            uint8_t b = static_cast<uint8_t>(val & 0xFF);
            ++uart_bytes;
#ifdef AEOT_WASM
            wasm_tx_buf.push_back(b);
#endif
            if ((b >= 32 && b < 127) || b == '\n' || b == '\r' || b == '\t') {
                std::putchar(b);
                if (b == '\n') std::fflush(stdout);
            } else {
                std::printf("<%02X>", b);
            }
            return;
        }
        if (off == 0x38) uart_imsc = static_cast<uint32_t>(val);
        else if (off == 0x44) { uart_ris &= ~static_cast<uint32_t>(val); if (!uart_rx_fifo.empty()) uart_ris |= 0x10U; }
        uart_regs[(off >> 2) & 1023] = static_cast<uint32_t>(val);
        return;
    }
    if (pa >= GICD_BASE && pa < GICD_END) {
        uint64_t off = pa - GICD_BASE;
        if (off == 0x100) gicd_isenabler0 |= static_cast<uint32_t>(val);
        else if (off == 0x180) gicd_isenabler0 &= ~static_cast<uint32_t>(val);
        else if (off == 0x104) {
            if (val & 2ULL) { gicd_isenabler0 |= (1U << 1); uart_gic_enabled = true; }
            if (val & (1ULL << 16)) vgpu::gic_enabled = true; // INTID 48
        } else if (off == 0x184) {
            if (val & 2ULL) { gicd_isenabler0 &= ~(1U << 1); uart_gic_enabled = false; }
            if (val & (1ULL << 16)) vgpu::gic_enabled = false;
        }
        else gicd_regs[(off >> 2) & 0x3FFF] = static_cast<uint32_t>(val);
        return;
    }
    if (pa >= GICC_BASE && pa < GICC_END) {
        uint64_t off = pa - GICC_BASE;
        if (off == 0x010) {  // GICC_EOIR
            uint32_t irq_id = static_cast<uint32_t>(val & 0x3FFULL);
            if (irq_id == 27U) timer_active = false;
            if (irq_id == UART_INTID) uart_irq_active = false;
            if (irq_id == vgpu::INTID) vgpu::irq_active = false;
            return;
        }
        gicc_regs[(off >> 2) & 0x3FFF] = static_cast<uint32_t>(val);
        return;
    }
}

static inline uint32_t fetch_insn(uint64_t va) {
    const uint64_t key = (va & ~0xFFCULL) | (uint64_t(cur_el) << 2);
    uint32_t w;
    if (__builtin_expect(key == fetch_key && fetch_gen == tlb_gen, 1)) {
        std::memcpy(&w, fetch_host + (va & 0xFFFULL), 4);
        return w;
    }
    uint64_t pa = translate(va, true, false, cur_el);
    if (pa >= RAM_BASE && pa < ram_end && (ram_end - pa) >= 4) {
        const uint64_t page_pa = pa & ~0xFFFULL;
        // Only reached when translate() allowed this EL to execute here. Cache it while the MMU is on.
        if (mmu_on && !(va & 3ULL) && page_pa >= RAM_BASE && (ram_end - page_pa) >= 0x1000ULL) {
            fetch_key = key; fetch_gen = tlb_gen; fetch_host = ram.data() + (page_pa - RAM_BASE);
        }
        std::memcpy(&w, ram.data() + (pa - RAM_BASE), 4);
        return w;
    }
    char buf[128];
    std::snprintf(buf, sizeof(buf), "IFetch outside RAM: va=0x%llX pa=0x%llX",
        (unsigned long long)va, (unsigned long long)pa);
    throw std::runtime_error(buf);
}

static void take_exception(uint64_t vec_off, uint64_t esr, uint64_t far,
                           bool set_far, uint64_t elr, bool is_irq = false) {
    uint64_t spsr = (uint64_t(fn) << 31) | (uint64_t(fz) << 30) |
                    (uint64_t(fc) << 29) | (uint64_t(fv) << 28) |
                    (daif & 0x3C0ULL) | (cur_el ? (spsel ? 5ULL : 4ULL) : 0ULL);
    excl_addr = M64; excl_valid = false;
    sr_vals[SR(3, 0, 4, 0, 0)] = spsr;
    sr_vals[SR(3, 0, 4, 0, 1)] = elr;
    if (!is_irq) sr_vals[SR(3, 0, 5, 2, 0)] = esr;
    if (set_far) sr_vals[SR(3, 0, 6, 0, 0)] = far;
    daif = 0x3C0ULL;
    uint64_t base_off = ((cur_el == 0 && (saw_el0 = true))) ? 0x400ULL : (spsel ? 0x200ULL : 0x000ULL);
    cur_el = 1;
    spsel = 1;
    pc = sr_vals[SR(3, 0, 12, 0, 0)] + base_off + vec_off;
}

static void take_irq() { take_exception(0x80ULL, 0, 0, false, pc, true); }
static inline void set_fp_nzcv(bool n, bool z, bool c, bool v) {
    fn = n; fz = z; fc = c; fv = v;
}

#include "neon_ops.h"
#include "asimd.h"

static void init_sysreg(uint32_t key, uint64_t val) {
    sr_vals[key] = val;
    sr_known[key] = true;
}

static std::vector<uint8_t> load_file(const char* path) {
    std::ifstream f(path, std::ios::binary | std::ios::ate);
    if (!f) {
        std::fprintf(stderr, "Failed to open %s\n", path);
        std::exit(1);
    }
    auto sz = static_cast<size_t>(f.tellg());
    f.seekg(0, std::ios::beg);
    std::vector<uint8_t> buf(sz);
    f.read(reinterpret_cast<char*>(buf.data()), static_cast<std::streamsize>(sz));
    return buf;
}

static void dump_state(const std::string& reason) {
    std::fflush(stdout);
    std::printf("\n=== STOP: %s ===\n", reason.c_str());
    std::printf("steps=%llu  pc=0x%llX  EL=%u  mmu=%s  SP=0x%llX  NZCV=%u%u%u%u  DAIF=0x%llX\n",
        (unsigned long long)steps, (unsigned long long)pc, cur_el, mmu_on ? "ON" : "OFF",
        (unsigned long long)get_sp(), fn, fz, fc, fv, (unsigned long long)daif);
    std::printf("SCTLR=0x%llX  TTBR0=0x%llX  TTBR1=0x%llX  TCR=0x%llX  VBAR=0x%llX\n",
        (unsigned long long)sr_vals[SR(3,0,1,0,0)], (unsigned long long)sr_vals[SR(3,0,2,0,0)],
        (unsigned long long)sr_vals[SR(3,0,2,0,1)], (unsigned long long)sr_vals[SR(3,0,2,0,2)],
        (unsigned long long)sr_vals[SR(3,0,12,0,0)]);
    int col = 0;
    for (int i = 0; i < 31; ++i) {
        if (!regs[i]) continue;
        std::printf("  X%d=0x%llX", i, (unsigned long long)regs[i]);
        if (++col % 5 == 0) std::putchar('\n');
    }
    if (col % 5) std::putchar('\n');
    std::printf("Recent trace:\n");
    uint64_t n = std::min<uint64_t>(hist_cnt, 20);
    size_t start = (hist_cnt >= 20) ? hist_pos : 0;
    for (uint64_t i = 0; i < n; ++i) {
        const auto& h = hist[(start + i) % 20];
        std::printf("  s=%llu pc=0x%llX w=0x%08X\n",
            (unsigned long long)h.s, (unsigned long long)h.pc, h.w);
    }
    std::printf("UART bytes emitted: %llu\n", (unsigned long long)uart_bytes);
}




static std::chrono::steady_clock::time_point aeot_t0 = std::chrono::steady_clock::now();
static std::string aeot_reason = "max_steps reached";

static std::string wasm_last_reason;
static uint64_t wasm_max_steps = 0;
static bool wasm_halted = false;


static __attribute__((always_inline)) inline int aeot_step_once(std::string& stop_reason) {
    if (!(daif & 0x80ULL) && sr_vals[SR(3,0,12,0,0)] != 0 && (timer_irq_pending() || uart_irq_pending() || vgpu::irq_pending())) {
        take_irq();
    }
    bool fetched = false;
    try {
        uint32_t w = fetch_insn(pc);
        fetched = true;
        uint64_t next_pc = (pc + 4ULL) & M64;
#ifndef AEOT_WASM
        hist[hist_pos] = {steps, pc, w};
        hist_pos = (hist_pos + 1) % 20;
        if (hist_cnt < 20) ++hist_cnt;
#endif
        ++steps;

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
                excl_addr = M64; excl_valid = false; // ERET clears the local exclusive monitor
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
                        else if (key == SR(3, 3, 14, 3, 1)) {
                            bool cond = (cntv_ctl & 1ULL) && (cntvct_raw() >= cntv_cval);
                            val = (cntv_ctl & 3ULL) | (cond ? 4ULL : 0ULL);
                        }
                        else if (key == SR(3, 3, 14, 3, 2)) val = cntv_cval;
                        else if (key == SR(3, 3, 14, 3, 0)) val = (cntv_cval - cntvct()) & 0xFFFFFFFFULL;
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
                                    mmu_on = new_mmu; fetch_key = M64;
                                    tlb_flush();
                                }
                            } else if (key == SR(3, 0, 2, 0, 0) || key == SR(3, 0, 2, 0, 1) || key == SR(3, 0, 2, 0, 2)) {
                                tlb_flush();
                            } else if (key == SR(3, 3, 14, 3, 1)) {
                                cntv_ctl = val & 3ULL;
                            } else if (key == SR(3, 3, 14, 3, 2)) {
                                cntv_cval = val;
                            } else if (key == SR(3, 3, 14, 3, 0)) {
                                int64_t delta = static_cast<int32_t>(val & 0xFFFFFFFFULL);
                                cntv_cval = (cntvct() + static_cast<uint64_t>(delta)) & M64;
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
                    if (crm == 0U && op2 == 3U) {
                        if (!timer_irq_pending() && !uart_irq_pending() && !vgpu::irq_pending() &&
                            (cntv_ctl & 1ULL) && !(cntv_ctl & 2ULL) && cntvct() < cntv_cval) {
                            uint64_t delta = cntv_cval - cntvct();
                            timer_skip += (delta > 24000000ULL) ? 24000000ULL : delta;
                        }
                        pc = next_pc;
                        if (++wfi_streak >= 16U) { stop_reason = "WFI idle halt"; return 1; }
                        return 0;
                    }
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
                uint64_t res;
                if (imms == 0U) res = rm_v;
                else {
                    uint32_t sh = imms & (bits - 1U);
                    res = (sh == 0U) ? rm_v : (((rn_v << (bits - sh)) | (rm_v >> sh)) & mask);
                }
                w_reg(rd, res, sf, false);
            }
        } else if (top4 == 0b0101U || top4 == 0b1101U) { // DP register
            if (!exec_dp2_crc32(w)) {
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
                            if (sa == static_cast<int64_t>(1ULL << 63) && sb == -1) res = (1ULL << 63) & mask;
                            else res = static_cast<uint64_t>(sa / sb) & mask;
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
            }
        } else if ((top4 & 0b0101U) == 0b0100U) { // Loads & Stores
            uint32_t rt = w & 0x1FU;
            uint32_t rn = (w >> 5) & 0x1FU;
            if (exec_neon_ldst(w)) {
                // handled by neon_ops.h
            } else if ((w & 0x3B000000U) == 0x18000000U) { // Literal load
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
                        vregs[rt] = {v1, (nb > 8U) ? mem_read((addr + 8ULL) & M64, 8U) : 0ULL};
                        vregs[rt2] = {v2, (nb > 8U) ? mem_read((addr + nb + 8ULL) & M64, 8U) : 0ULL};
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
                        if (nb > 8U) mem_write((addr + 8ULL) & M64, vregs[rt].hi, 8U);
                        mem_write((addr + nb) & M64, vregs[rt2].lo, std::min<uint32_t>(nb, 8U));
                        if (nb > 8U) mem_write((addr + nb + 8ULL) & M64, vregs[rt2].hi, 8U);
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
                } else if (o1 == 1U) {
                    uint32_t rt2 = (w >> 10) & 0x1FU;
                    uint32_t nb_p = (sz == 2U) ? 4U : 8U;
                    if (is_ld) {
                        excl_addr = addr;
                        excl_valid = true;
                        w_reg(rt, mem_read(addr, nb_p), sz == 3U);
                        w_reg(rt2, mem_read((addr + nb_p) & M64, nb_p), sz == 3U);
                    } else {
                        if (excl_valid && excl_addr == addr) {
                            mem_write(addr, r_reg(rt, sz == 3U), nb_p);
                            mem_write((addr + nb_p) & M64, r_reg(rt2, sz == 3U), nb_p);
                            w_reg(rs, 0, 0);
                        } else {
                            w_reg(rs, 1, 0);
                        }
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
        } else if ((top4 & 0b0111U) == 0b0111U) { // Data Processing - SIMD & FP
            if (!exec_asimd(w) && !exec_scalar_fp(w)) {
                if (!exec_neon(w)) {
                    static uint32_t unimpl_logged = 0;
                    if (unimpl_logged < 64U) {
                        ++unimpl_logged;
                        std::printf("[AEoT] unimplemented SIMD/FP insn %08X at pc=%llX (treated as NOP)\n", w, (unsigned long long)pc);
                    }
                }
            }
        }

        wfi_streak = 0U;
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

int main(int argc, char** argv) {
    uint64_t max_steps = (argc > 1) ? std::strtoull(argv[1], nullptr, 0) : 1000000000ULL;
    const char* dtb_file = (argc > 2) ? argv[2] : DTB_PATH;
    const char* initrd_file = (argc > 3) ? argv[3] : nullptr;
    uint64_t initrd_addr = (argc > 4) ? std::strtoull(argv[4], nullptr, 0) : 0x49000000ULL;
    uint64_t ram_arg = (argc > 5) ? std::strtoull(argv[5], nullptr, 0) : RAM_DEFAULT_SIZE;

    ram_size = std::max<uint64_t>(ram_arg, RAM_DEFAULT_SIZE);
    ram_size = (ram_size + 0xFFFULL) & ~0xFFFULL;
    ram_end = RAM_BASE + ram_size;
    ram.assign(static_cast<size_t>(ram_size), 0);
    auto img = load_file(IMAGE_PATH);
    auto dtb = load_file(dtb_file);
    std::memcpy(ram.data(), img.data(), img.size());
    std::memcpy(ram.data() + (DTB_ADDR - RAM_BASE), dtb.data(), dtb.size());
    std::printf("[+] Loaded Image (%zu B) @ 0x%llX, DTB (%zu B) @ 0x%llX (max_steps=%llu)\n",
        img.size(), (unsigned long long)RAM_BASE, dtb.size(), (unsigned long long)DTB_ADDR,
        (unsigned long long)max_steps);
    if (initrd_file && initrd_file[0]) {
        auto rd = load_file(initrd_file);
        if (initrd_addr < RAM_BASE || initrd_addr + rd.size() > ram_end)
            throw std::runtime_error("initrd out of RAM bounds");
        std::memcpy(ram.data() + (initrd_addr - RAM_BASE), rd.data(), rd.size());
        std::printf("[+] Loaded initrd (%zu B) @ 0x%llX\n", rd.size(), (unsigned long long)initrd_addr);
    }
    std::fflush(stdout);

    init_sysreg(SR(3,0,0,0,0), 0x411FD070ULL);          // MIDR_EL1
    init_sysreg(SR(3,0,0,0,5), 0x80000000ULL);          // MPIDR_EL1
    init_sysreg(SR(3,0,0,0,6), 0);                      // REVIDR_EL1
    init_sysreg(SR(3,0,0,1,0), 0);                      // ID_PFR0_EL1
    init_sysreg(SR(3,0,0,4,0), 0x11ULL);                // ID_AA64PFR0_EL1
    init_sysreg(SR(3,0,0,4,1), 0);                      // ID_AA64PFR1_EL1
    init_sysreg(SR(3,0,0,5,0), 0);                      // ID_AA64DFR0_EL1
    init_sysreg(SR(3,0,0,5,1), 0);                      // ID_AA64DFR1_EL1
    init_sysreg(SR(3,0,0,6,0), 0);                      // ID_AA64ISAR0_EL1
    init_sysreg(SR(3,0,0,6,1), 0);                      // ID_AA64ISAR1_EL1
    init_sysreg(SR(3,0,0,6,2), 0);                      // ID_AA64ISAR2_EL1
    init_sysreg(SR(3,0,0,7,0), 0x0F000022ULL);          // ID_AA64MMFR0_EL1
    init_sysreg(SR(3,0,0,7,1), 0);                      // ID_AA64MMFR1_EL1
    init_sysreg(SR(3,0,0,7,2), 0);                      // ID_AA64MMFR2_EL1
    init_sysreg(SR(3,0,1,0,0), 0x30D00800ULL);          // SCTLR_EL1
    init_sysreg(SR(3,0,1,0,1), 0);                      // ACTLR_EL1
    init_sysreg(SR(3,0,1,0,2), 0x00300000ULL);          // CPACR_EL1
    init_sysreg(SR(3,0,2,0,0), 0);                      // TTBR0_EL1
    init_sysreg(SR(3,0,2,0,1), 0);                      // TTBR1_EL1
    init_sysreg(SR(3,0,2,0,2), 0);                      // TCR_EL1
    init_sysreg(SR(3,0,4,0,0), 0);                      // SPSR_EL1
    init_sysreg(SR(3,0,4,0,1), 0);                      // ELR_EL1
    init_sysreg(SR(3,0,5,2,0), 0);                      // ESR_EL1
    init_sysreg(SR(3,0,6,0,0), 0);                      // FAR_EL1
    init_sysreg(SR(3,0,10,2,0), 0);                     // MAIR_EL1
    init_sysreg(SR(3,0,12,0,0), 0);                     // VBAR_EL1
    init_sysreg(SR(3,0,13,0,1), 0);                     // CONTEXTIDR_EL1
    init_sysreg(SR(3,0,13,0,4), 0);                     // TPIDR_EL1
    init_sysreg(SR(3,0,14,1,0), 0);                     // CNTKCTL_EL1
    init_sysreg(SR(3,3,0,0,1), 0x84448004ULL);          // CTR_EL0
    init_sysreg(SR(3,3,0,0,7), 0x00000010ULL);          // DCZID_EL0
    init_sysreg(SR(3,3,13,0,2), 0);                     // TPIDR_EL0
    init_sysreg(SR(3,3,13,0,3), 0);                     // TPIDRRO_EL0
    init_sysreg(SR(3,3,14,0,0), 24000000ULL);           // CNTFRQ_EL0
    init_sysreg(SR(3,3,14,3,0), 0);                     // CNTV_TVAL_EL0
    init_sysreg(SR(3,3,14,3,1), 0);                     // CNTV_CTL_EL0
    init_sysreg(SR(3,3,14,3,2), 0);                     // CNTV_CVAL_EL0
    init_sysreg(SR(3,1,0,0,1), 0);                      // CLIDR_EL1
    init_sysreg(SR(3,0,0,4,4), 0);                      // ID_AA64ZFR0_EL1
    init_sysreg(SR(3,0,0,4,5), 0);                      // ID_AA64SMFR0_EL1
    init_sysreg(SR(3,3,4,4,0), 0);                      // FPCR
    init_sysreg(SR(3,3,4,4,1), 0);                      // FPSR

    gicd_regs[0x004 / 4] = 0x00000001U;
    gicc_regs[0x0FC / 4] = 0x0200043BU;
    regs[0] = DTB_ADDR;

    aeot_t0 = std::chrono::steady_clock::now(); auto& t0 = aeot_t0;
    aeot_reason = "max_steps reached"; auto& reason = aeot_reason;

    try {
        while (max_steps == 0 || steps < max_steps) {
            if (aeot_step_once(reason) != 0) break;
        }
    } catch (const std::exception& e) {
        reason = std::string("ERROR: ") + e.what();
    }

    double dt = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    dump_state(reason);
    std::printf("Elapsed: %.3fs (%.0f steps/s)\n", dt, steps / std::max(dt, 1e-6));
    return 0;
}


#ifdef AEOT_WASM
#include "dec.h"
#ifdef __EMSCRIPTEN__
#include "jit.h"
#endif

extern "C" {

void aeot_init(uint64_t max_steps) {
    dec::flush();
#ifdef __EMSCRIPTEN__
    jit::flush();
#endif
    ram_size = RAM_DEFAULT_SIZE;
    ram_end = RAM_BASE + ram_size;
    ram.assign(static_cast<size_t>(ram_size), 0);
    std::memset(uart_regs, 0, sizeof(uart_regs));
    std::memset(gicd_regs, 0, sizeof(gicd_regs));
    std::memset(gicc_regs, 0, sizeof(gicc_regs));
    std::memset(sr_vals, 0, sizeof(sr_vals));
    std::memset(sr_known, 0, sizeof(sr_known));
    std::memset(regs, 0, sizeof(regs));
    std::memset(vregs, 0, sizeof(vregs));
    uart_rx_fifo.clear();
    wasm_tx_buf.clear();
    uart_ris = 0; uart_imsc = 0; uart_irq_active = false; uart_gic_enabled = false;
    gicd_isenabler0 = 0; uart_bytes = 0; steps = 0;
    vgpu::reset();
    sp_el0 = 0; sp_el1 = 0; spsel = 1; cur_el = 1;
    fn = fz = fc = fv = 0; daif = 0x3C0ULL; mmu_on = false;
    excl_addr = M64; excl_valid = false; wfi_streak = 0;
    cntv_ctl = 0; cntv_cval = 0; timer_skip = 0; timer_active = false;
    cntvct_jitter_acc = 0; cntvct_rng_state = 0x9E3779B97F4A7C15ULL;
    hist_pos = 0; hist_cnt = 0; pc = RAM_BASE;
    fetch_key = M64; fetch_gen = 0; fetch_host = nullptr;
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
}

int aeot_set_ram_size(uint64_t size) {
    dec::flush();
#ifdef __EMSCRIPTEN__
    jit::flush();
#endif
    // Grow (never shrink) the guest RAM region from RAM_BASE upward, preserving
    // any already-loaded boot blobs in the first ram_size bytes.
    constexpr uint64_t MAX_RAM_SIZE = 0x1C0000000ULL;  // 7 GiB; needs -sMAXIMUM_MEMORY=8gb
    if (size < RAM_DEFAULT_SIZE) size = RAM_DEFAULT_SIZE;
    size = (size + 0xFFFULL) & ~0xFFFULL;
    if (size > MAX_RAM_SIZE) return -1;
    if (size <= ram_size) return 0;
    try {
        ram.resize(static_cast<size_t>(size), 0);
        fetch_key = M64;
    } catch (...) {
        return -2;
    }
    ram_size = size;
    ram_end = RAM_BASE + ram_size;
    tlb_flush();
    return 0;
}

int aeot_load_blob(uint32_t kind, const uint8_t* data, uint32_t len, uint64_t paddr) {
    (void)kind;
    if (!data || len == 0) return -1;
    if (paddr < RAM_BASE || paddr >= ram_end || (ram_end - paddr) < len) return -2;
    std::memcpy(ram.data() + (paddr - RAM_BASE), data, len);
    if (paddr == RAM_BASE && len >= 16) {
        pc = RAM_BASE;
    }
    return 0;
}

void aeot_uart_push(const uint8_t* data, uint32_t len) {
    if (!data || len == 0) return;
    for (uint32_t i = 0; i < len; ++i) {
        uint8_t b = data[i];
        if (b == 13) b = 10;
        uart_rx_fifo.push_back(b);
    }
    uart_ris |= 0x10U;
}

// Screen: serial changes on every flush. Copy returns the bytes written (RGBA), 0 if there is no picture.
uint32_t aeot_fb_serial() { return vgpu::fb_serial; }
uint32_t aeot_fb_width() { return vgpu::fb_w; }
uint32_t aeot_fb_height() { return vgpu::fb_h; }
uint32_t aeot_fb_copy(uint8_t* out, uint32_t max_len) {
    if (!out || vgpu::fb.empty() || vgpu::fb.size() > max_len) return 0;
    std::memcpy(out, vgpu::fb.data(), vgpu::fb.size());
    return static_cast<uint32_t>(vgpu::fb.size());
}

uint32_t aeot_uart_pop(uint8_t* out, uint32_t max_len) {
    if (!out || max_len == 0 || wasm_tx_buf.empty()) return 0;
    uint32_t n = std::min<uint32_t>(max_len, static_cast<uint32_t>(wasm_tx_buf.size()));
    std::memcpy(out, wasm_tx_buf.data(), n);
    wasm_tx_buf.erase(wasm_tx_buf.begin(), wasm_tx_buf.begin() + n);
    return n;
}

uint32_t aeot_step(uint32_t budget) {
    if (wasm_halted) return 2;
    uint32_t ran = 0;
#ifdef __EMSCRIPTEN__
    const bool use_jit = jit::on;
#else
    const bool use_jit = false;
#endif
    if ((use_jit || dec::on) && wasm_max_steps == 0) {
        while (ran < budget) {
            uint32_t n = 0;
#ifdef __EMSCRIPTEN__
            if (use_jit) n = jit::run();
#endif
            if (!n && dec::on) n = dec::run();
            if (n) { ran += n; continue; }
            // Interpret one instruction, or without the decode cache the rest of this basic block.
            uint64_t next;
            do {
                next = pc + 4;
                if (aeot_step_once(wasm_last_reason) != 0) { wasm_halted = true; return 2; }
                ++ran;
            } while (!dec::on && pc == next && ran < budget);
        }
        return 0;
    }
    if (wasm_max_steps == 0) {
        while (ran < budget) {
            if (aeot_step_once(wasm_last_reason) != 0) {
                wasm_halted = true;
                return 2;
            }
            ++ran;
        }
    } else {
        while (ran < budget) {
            if (steps >= wasm_max_steps) {
                wasm_last_reason = "max_steps reached";
                return 1;
            }
            if (aeot_step_once(wasm_last_reason) != 0) {
                wasm_halted = true;
                return 2;
            }
            ++ran;
        }
    }
    return 0;
}

uint64_t aeot_steps(void) { return steps; }
uint32_t aeot_ram_ptr(void) { return static_cast<uint32_t>(reinterpret_cast<uintptr_t>(ram.data())); }
uint32_t aeot_ram_size(void) { return static_cast<uint32_t>(ram.size()); }

} // extern "C"
#endif

#ifdef AEOT_WASM
extern "C" {
const char* aeot_last_error() { return wasm_last_reason.c_str(); }
uint32_t aeot_pc_lo() { return static_cast<uint32_t>(pc & 0xFFFFFFFFULL); }
uint32_t aeot_pc_hi() { return static_cast<uint32_t>(pc >> 32); }
uint32_t aeot_steps_lo() { return static_cast<uint32_t>(steps & 0xFFFFFFFFULL); }
uint32_t aeot_steps_hi() { return static_cast<uint32_t>(steps >> 32); }
uint32_t aeot_halted() { return wasm_halted ? 1U : 0U; }
void aeot_dec_set(uint32_t enable) { dec::on = enable != 0; }
uint32_t aeot_dec_on() { return dec::on ? 1U : 0U; }
uint32_t aeot_dec_share() { return steps ? static_cast<uint32_t>(dec::insns * 100 / steps) : 0U; }
#ifdef __EMSCRIPTEN__
void aeot_jit_set(uint32_t enable) { jit::on = enable != 0; }
uint32_t aeot_jit_on() { return jit::on ? 1U : 0U; }
uint32_t aeot_jit_blocks() { return static_cast<uint32_t>(jit::compiled); }
uint32_t aeot_jit_share() { return steps ? static_cast<uint32_t>(jit::insns * 100 / steps) : 0U; }
#endif
}
#endif
