import struct
import sys
import time
from collections import deque
from pathlib import Path

VIRT_DIR = Path(r"C:\Users\bento\Downloads\Pixel_Tablet_Image_(tangorpro)\tangorpro\tangorpro-files\aeot_extracted\virt")
IMAGE_PATH = VIRT_DIR / "Image"
DTB_PATH = VIRT_DIR / "aeot_virt.dtb"

RAM_BASE = 0x40000000
RAM_SIZE = 0x10000000  # 256 MB
RAM_END = RAM_BASE + RAM_SIZE
DTB_ADDR = 0x48000000

GICD_BASE, GICD_END = 0x08000000, 0x08010000
GICC_BASE, GICC_END = 0x08010000, 0x08020000
UART_BASE, UART_END = 0x09000000, 0x09001000

M32 = 0xFFFFFFFF
M64 = 0xFFFFFFFFFFFFFFFF
MAX_STEPS = 100_000_000


def sext(v, bits):
    s = 1 << (bits - 1)
    return (v & (s - 1)) - (v & s)


def ror(v, r, bits):
    mask = (1 << bits) - 1
    v &= mask
    r %= bits
    if r == 0:
        return v
    return ((v >> r) | (v << (bits - r))) & mask


def decode_bit_masks(N, imms, immr, bits):
    val = (N << 6) | ((~imms) & 0x3F)
    ln = val.bit_length() - 1
    if ln < 1:
        return 0, 0
    levels = (1 << ln) - 1
    s = imms & levels
    r = immr & levels
    esize = 1 << ln
    welem = (1 << (s + 1)) - 1
    wpat = ror(welem, r, esize)
    tpat = (1 << (((s - r) & levels) + 1)) - 1
    wmask = tmask = 0
    for shift in range(0, bits, esize):
        wmask |= wpat << shift
        tmask |= tpat << shift
    mask = (1 << bits) - 1
    return wmask & mask, tmask & mask


# Load RAM + DTB
ram = bytearray(RAM_SIZE)
img = IMAGE_PATH.read_bytes()
dtb = DTB_PATH.read_bytes()
ram[0 : len(img)] = img
ram[DTB_ADDR - RAM_BASE : DTB_ADDR - RAM_BASE + len(dtb)] = dtb
print(f"[+] Loaded Image ({len(img):,} B) @ 0x{RAM_BASE:X}, DTB ({len(dtb):,} B) @ 0x{DTB_ADDR:X}")

# CPU state (EL1h)
regs = [0] * 31
vregs = [0] * 32
sp_el0 = 0
sp_el1 = 0
spsel = 1  # EL1h
pc = RAM_BASE
fn = fz = fc = fv = 0
daif = 0x3C0

sysregs = {
    (3, 0, 0, 0, 0): 0x411FD070,          # MIDR_EL1: Cortex-A57 r1p0
    (3, 0, 0, 0, 5): 0x80000000,          # MPIDR_EL1: CPU 0
    (3, 0, 0, 0, 6): 0x00000000,          # REVIDR_EL1
    (3, 0, 0, 1, 0): 0x00000000,          # ID_PFR0_EL1
    (3, 0, 0, 4, 0): 0x0000000000000011,  # ID_AA64PFR0_EL1 (EL0/EL1 A64, FP/ASIMD, GIC=MMIO)
    (3, 0, 0, 4, 1): 0x0000000000000000,  # ID_AA64PFR1_EL1
    (3, 0, 0, 5, 0): 0x0000000000000000,  # ID_AA64DFR0_EL1
    (3, 0, 0, 5, 1): 0x0000000000000000,  # ID_AA64DFR1_EL1
    (3, 0, 0, 6, 0): 0x0000000000000000,  # ID_AA64ISAR0_EL1
    (3, 0, 0, 6, 1): 0x0000000000000000,  # ID_AA64ISAR1_EL1
    (3, 0, 0, 6, 2): 0x0000000000000000,  # ID_AA64ISAR2_EL1
    (3, 0, 0, 7, 0): 0x000000000F000022,  # ID_AA64MMFR0_EL1 (4KB only, 16b ASID, 40b PA)
    (3, 0, 0, 7, 1): 0x0000000000000000,  # ID_AA64MMFR1_EL1
    (3, 0, 0, 7, 2): 0x0000000000000000,  # ID_AA64MMFR2_EL1
    (3, 0, 1, 0, 0): 0x0000000030D00800,  # SCTLR_EL1 (MMU off)
    (3, 0, 1, 0, 1): 0x0000000000000000,  # ACTLR_EL1
    (3, 0, 1, 0, 2): 0x0000000000300000,  # CPACR_EL1 (FPEN=0b11)
    (3, 0, 2, 0, 0): 0,                   # TTBR0_EL1
    (3, 0, 2, 0, 1): 0,                   # TTBR1_EL1
    (3, 0, 2, 0, 2): 0,                   # TCR_EL1
    (3, 0, 4, 0, 0): 0,                   # SPSR_EL1
    (3, 0, 4, 0, 1): 0,                   # ELR_EL1
    (3, 0, 5, 2, 0): 0,                   # ESR_EL1
    (3, 0, 6, 0, 0): 0,                   # FAR_EL1
    (3, 0, 10, 2, 0): 0,                  # MAIR_EL1
    (3, 0, 12, 0, 0): 0,                  # VBAR_EL1
    (3, 0, 13, 0, 1): 0,                  # CONTEXTIDR_EL1
    (3, 0, 13, 0, 4): 0,                  # TPIDR_EL1
    (3, 3, 0, 0, 1): 0x84448004,          # CTR_EL0 (64B I/D lines)
    (3, 3, 0, 0, 7): 0x00000010,          # DCZID_EL0 (DZP=1)
    (3, 3, 13, 0, 2): 0,                  # TPIDR_EL0
    (3, 3, 13, 0, 3): 0,                  # TPIDRRO_EL0
    (3, 3, 14, 0, 0): 24_000_000,         # CNTFRQ_EL0
}
SYSREG_NAMES = {
    (3, 0, 0, 0, 0): "MIDR_EL1", (3, 0, 0, 0, 5): "MPIDR_EL1",
    (3, 0, 0, 4, 0): "ID_AA64PFR0_EL1", (3, 0, 0, 7, 0): "ID_AA64MMFR0_EL1",
    (3, 0, 1, 0, 0): "SCTLR_EL1", (3, 0, 1, 0, 2): "CPACR_EL1",
    (3, 0, 2, 0, 0): "TTBR0_EL1", (3, 0, 2, 0, 1): "TTBR1_EL1", (3, 0, 2, 0, 2): "TCR_EL1",
    (3, 0, 10, 2, 0): "MAIR_EL1", (3, 0, 12, 0, 0): "VBAR_EL1",
    (3, 0, 13, 0, 4): "TPIDR_EL1", (3, 3, 0, 0, 1): "CTR_EL0",
    (3, 3, 14, 0, 0): "CNTFRQ_EL0", (3, 3, 14, 0, 2): "CNTVCT_EL0",
    (3, 4, 1, 0, 0): "SCTLR_EL2", (3, 4, 1, 1, 0): "HCR_EL2",
}
unknown_sr_logged = set()
mmio_logged = 0
uart_buf = []
uart_regs = {}
gicd_regs = {0x004: 0x00000001}  # GICD_TYPER: 64 IRQs, 1 CPU
gicc_regs = {0x0FC: 0x0200043B}  # GICC_IIDR
PL011_ID = {
    0xFE0: 0x11, 0xFE4: 0x10, 0xFE8: 0x14, 0xFEC: 0x00,
    0xFF0: 0x0D, 0xFF4: 0xF0, 0xFF8: 0x05, 0xFFC: 0xB1,
}

# Initial boot args: X0 = DTB, X1=X2=X3=0
regs[0] = DTB_ADDR

tlb = {}
mmu_on = False
excl_addr = -1
steps = 0
hist = deque(maxlen=20)
wfi_streak = 0


def get_sp():
    return sp_el1 if spsel else sp_el0


def set_sp(v):
    global sp_el0, sp_el1
    if spsel:
        sp_el1 = v & M64
    else:
        sp_el0 = v & M64


def r_reg(i, sf=1, use_sp=False):
    if i == 31:
        v = get_sp() if use_sp else 0
    else:
        v = regs[i]
    return v if sf else (v & M32)


def w_reg(i, val, sf=1, use_sp=False):
    if i == 31:
        if use_sp:
            set_sp(val)
    else:
        regs[i] = (val & M64) if sf else (val & M32)


def cond_ok(c):
    if c == 14 or c == 15:
        return True
    base = c >> 1
    if base == 0:
        res = fz == 1
    elif base == 1:
        res = fc == 1
    elif base == 2:
        res = fn == 1
    elif base == 3:
        res = fv == 1
    elif base == 4:
        res = (fc == 1 and fz == 0)
    elif base == 5:
        res = (fn == fv)
    else:
        res = (fz == 0 and fn == fv)
    return (not res) if (c & 1) else res


def add_carry(a, b, cin, bits, set_flags):
    global fn, fz, fc, fv
    mask = (1 << bits) - 1
    ua, ub = a & mask, b & mask
    usum = ua + ub + cin
    res = usum & mask
    if set_flags:
        sign = 1 << (bits - 1)
        sa = ua - (1 << bits) if (ua & sign) else ua
        sb = ub - (1 << bits) if (ub & sign) else ub
        ssum = sa + sb + cin
        sres = res - (1 << bits) if (res & sign) else res
        fn = (res >> (bits - 1)) & 1
        fz = 1 if res == 0 else 0
        fc = 1 if usum != res else 0
        fv = 1 if ssum != sres else 0
    return res


def shift_val(val, stype, amt, bits):
    mask = (1 << bits) - 1
    v = val & mask
    if amt == 0:
        return v
    if stype == 0:
        return (v << amt) & mask if amt < bits else 0
    if stype == 1:
        return (v >> amt) if amt < bits else 0
    if stype == 2:
        sv = v - (1 << bits) if (v & (1 << (bits - 1))) else v
        return (sv >> min(amt, bits - 1)) & mask
    return ror(v, amt, bits)


def extend_val(val, opt, shift, bits):
    if opt == 0:
        v = val & 0xFF
    elif opt == 1:
        v = val & 0xFFFF
    elif opt == 2:
        v = val & M32
    elif opt == 3:
        v = val & M64
    elif opt == 4:
        v = sext(val & 0xFF, 8)
    elif opt == 5:
        v = sext(val & 0xFFFF, 16)
    elif opt == 6:
        v = sext(val & M32, 32)
    else:
        v = sext(val & M64, 64)
    return (v << shift) & ((1 << bits) - 1)


def read_pa_u64(pa):
    if RAM_BASE <= pa <= RAM_END - 8:
        return int.from_bytes(ram[pa - RAM_BASE : pa - RAM_BASE + 8], "little")
    return 0


def translate(va, is_exec=False, is_write=False):
    va &= M64
    if not mmu_on:
        return va
    page = va >> 12
    hit = tlb.get(page)
    if hit is not None:
        return hit | (va & 0xFFF)
    tcr = sysregs[(3, 0, 2, 0, 2)]
    top = (va >> 55) & 1
    if top:
        tb = sysregs[(3, 0, 2, 0, 1)] & 0x0000FFFFFFFFF000
        tsz = (tcr >> 16) & 0x3F
    else:
        tb = sysregs[(3, 0, 2, 0, 0)] & 0x0000FFFFFFFFF000
        tsz = tcr & 0x3F
    va_bits = 64 - tsz
    if va_bits > 39:
        start_lvl = 0
    elif va_bits > 30:
        start_lvl = 1
    elif va_bits > 21:
        start_lvl = 2
    else:
        start_lvl = 3
    table = tb
    for lvl in range(start_lvl, 4):
        sh = 39 - 9 * lvl
        idx = (va >> sh) & 0x1FF
        desc = read_pa_u64(table + idx * 8)
        dtype = desc & 3
        if dtype == 0 or dtype == 2:
            raise RuntimeError(f"MMU translation fault va=0x{va:X} lvl={lvl} desc=0x{desc:X} (exec={is_exec}, wr={is_write})")
        if lvl < 3 and dtype == 3:
            table = desc & 0x0000FFFFFFFFF000
            continue
        if lvl == 3 and dtype == 3:
            pa_base = desc & 0x0000FFFFFFFFF000
            tlb[page] = pa_base
            return pa_base | (va & 0xFFF)
        if lvl in (1, 2) and dtype == 1:
            mask = (1 << sh) - 1
            pa_base = (desc & 0x0000FFFFFFFFF000) & ~mask
            pa = pa_base | (va & mask)
            tlb[page] = pa & ~0xFFF
            return pa
        raise RuntimeError(f"MMU bad desc va=0x{va:X} lvl={lvl} desc=0x{desc:X}")
    raise RuntimeError(f"MMU fell off va=0x{va:X}")


def mem_read(va, nbytes):
    global mmio_logged
    pa = translate(va, is_write=False)
    if RAM_BASE <= pa and pa + nbytes <= RAM_END:
        off = pa - RAM_BASE
        return int.from_bytes(ram[off : off + nbytes], "little")
    if UART_BASE <= pa < UART_END:
        off = pa - UART_BASE
        if off == 0x018:  # UARTFR: TXFE | RXFE
            return 0x90
        if off in PL011_ID:
            return PL011_ID[off]
        return uart_regs.get(off, 0)
    if GICD_BASE <= pa < GICD_END:
        return gicd_regs.get(pa - GICD_BASE, 0)
    if GICC_BASE <= pa < GICC_END:
        off = pa - GICC_BASE
        if off == 0x00C:  # GICC_IAR -> spurious
            return 0x3FF
        return gicc_regs.get(off, 0)
    if mmio_logged < 40:
        mmio_logged += 1
        print(f"\n[MMIO R] step={steps} pc=0x{pc:X} va=0x{va:X} pa=0x{pa:X} ({nbytes}B) -> 0")
    return 0


def mem_write(va, val, nbytes):
    global mmio_logged
    pa = translate(va, is_write=True)
    if RAM_BASE <= pa and pa + nbytes <= RAM_END:
        off = pa - RAM_BASE
        ram[off : off + nbytes] = (val & ((1 << (nbytes * 8)) - 1)).to_bytes(nbytes, "little")
        return
    if UART_BASE <= pa < UART_END:
        off = pa - UART_BASE
        if off == 0x000:
            b = val & 0xFF
            ch = chr(b) if (32 <= b < 127 or b in (10, 13, 9)) else f"<{b:02X}>"
            uart_buf.append(ch)
            sys.stdout.write(ch)
            sys.stdout.flush()
            return
        uart_regs[off] = val & M32
        return
    if GICD_BASE <= pa < GICD_END:
        gicd_regs[pa - GICD_BASE] = val & M32
        return
    if GICC_BASE <= pa < GICC_END:
        gicc_regs[pa - GICC_BASE] = val & M32
        return
    if mmio_logged < 40:
        mmio_logged += 1
        print(f"\n[MMIO W] step={steps} pc=0x{pc:X} va=0x{va:X} pa=0x{pa:X} ({nbytes}B) = 0x{val:X}")


def fetch_insn(va):
    pa = translate(va, is_exec=True)
    if RAM_BASE <= pa <= RAM_END - 4:
        off = pa - RAM_BASE
        return struct.unpack_from("<I", ram, off)[0]
    raise RuntimeError(f"IFetch outside RAM: va=0x{va:X} pa=0x{pa:X}")


def dump_state(reason):
    print(f"\n=== STOP: {reason} ===")
    print(f"steps={steps:,}  pc=0x{pc:X}  mmu={'ON' if mmu_on else 'OFF'}  SP=0x{get_sp():X}  NZCV={fn}{fz}{fc}{fv}")
    print(f"SCTLR=0x{sysregs[(3,0,1,0,0)]:X}  TTBR0=0x{sysregs[(3,0,2,0,0)]:X}  TTBR1=0x{sysregs[(3,0,2,0,1)]:X}  TCR=0x{sysregs[(3,0,2,0,2)]:X}  VBAR=0x{sysregs[(3,0,12,0,0)]:X}")
    parts = [f"X{i}=0x{regs[i]:X}" for i in range(31) if regs[i]]
    for k in range(0, len(parts), 5):
        print("  " + "  ".join(parts[k : k + 5]))
    print("Recent trace:")
    for hs, hp, hw in hist:
        print(f"  s={hs} pc=0x{hp:X} w=0x{hw:08X}")
    print(f"UART bytes emitted: {len(uart_buf)}")


t0 = time.time()
reason = "max_steps reached"
try:
    while steps < MAX_STEPS:
        w = fetch_insn(pc)
        next_pc = (pc + 4) & M64
        hist.append((steps, pc, w))
        if (steps & 0x1FFFFF) == 0:
            print(f"[PROG] s={steps:,} pc=0x{pc:X} X19=0x{regs[19]:X} X20=0x{regs[20]:X} ({steps/max(time.time()-t0,1e-6):,.0f}/s)", flush=True)
        if pc == 0xFFFFFFC009004EEC:
            print(f"[SCS RETURN] s={steps:,} X19=0x{regs[19]:X} X20=0x{regs[20]:X}", flush=True)
        steps += 1
        wfi_hit = False

        top4 = (w >> 25) & 0xF

        # NOP fast path
        if w == 0xD503201F:
            pass

        # --- Branches, System, Exceptions ---
        elif top4 in (0b1010, 0b1011):
            if (w & 0x7C000000) == 0x14000000:  # B / BL
                target = (pc + (sext(w & 0x3FFFFFF, 26) << 2)) & M64
                if w & 0x80000000:
                    regs[30] = next_pc
                next_pc = target
            elif (w & 0xFF000010) == 0x54000000:  # B.cond
                if cond_ok(w & 0xF):
                    next_pc = (pc + (sext((w >> 5) & 0x7FFFF, 19) << 2)) & M64
            elif (w & 0x7E000000) == 0x34000000:  # CBZ / CBNZ
                sf = w >> 31
                v = r_reg(w & 0x1F, sf)
                nz = (w >> 24) & 1
                if (v != 0) if nz else (v == 0):
                    next_pc = (pc + (sext((w >> 5) & 0x7FFFF, 19) << 2)) & M64
            elif (w & 0x7E000000) == 0x36000000:  # TBZ / TBNZ
                bit = ((w >> 31) << 5) | ((w >> 19) & 0x1F)
                v = (r_reg(w & 0x1F, 1) >> bit) & 1
                nz = (w >> 24) & 1
                if v == nz:
                    next_pc = (pc + (sext((w >> 5) & 0x3FFF, 14) << 2)) & M64
            elif (w & 0xFFFFFC1F) == 0xD61F0000:  # BR
                next_pc = r_reg((w >> 5) & 0x1F, 1)
            elif (w & 0xFFFFFC1F) == 0xD63F0000:  # BLR
                tgt = r_reg((w >> 5) & 0x1F, 1)
                regs[30] = next_pc
                next_pc = tgt
            elif (w & 0xFFFFFC1F) == 0xD65F0000:  # RET
                next_pc = r_reg((w >> 5) & 0x1F, 1)
            elif (w & 0xFFC00000) == 0xD5000000:  # SYS / MRS / MSR / BAR / HINT
                L = (w >> 21) & 1
                op0 = (w >> 19) & 3
                op1 = (w >> 16) & 7
                crn = (w >> 12) & 0xF
                crm = (w >> 8) & 0xF
                op2 = (w >> 5) & 7
                rt = w & 0x1F
                if op0 in (2, 3):
                    key = (op0, op1, crn, crm, op2)
                    if L:  # MRS
                        if key == (3, 0, 4, 2, 0):
                            val = spsel
                        elif key == (3, 0, 4, 2, 2):
                            val = 0x4  # EL1
                        elif key == (3, 3, 4, 2, 1):
                            val = daif
                        elif key == (3, 3, 4, 2, 0):
                            val = (fn << 31) | (fz << 30) | (fc << 29) | (fv << 28)
                        elif key == (3, 0, 4, 1, 0):
                            val = sp_el0
                        elif key == (3, 3, 14, 0, 2) or key == (3, 3, 14, 0, 1):
                            val = steps * 4  # CNTVCT/CNTPCT monotonic ticks
                        elif key in sysregs:
                            val = sysregs[key]
                        else:
                            if key not in unknown_sr_logged:
                                unknown_sr_logged.add(key)
                                print(f"\n[SYSREG R->0] S{op0}_{op1}_C{crn}_C{crm}_{op2} @ pc=0x{pc:X}")
                            val = 0
                        w_reg(rt, val, 1)
                    else:  # MSR
                        val = r_reg(rt, 1)
                        if key == (3, 0, 4, 2, 0):
                            spsel = val & 1
                        elif key == (3, 3, 4, 2, 1):
                            daif = val & 0x3C0
                        elif key == (3, 3, 4, 2, 0):
                            fn = (val >> 31) & 1
                            fz = (val >> 30) & 1
                            fc = (val >> 29) & 1
                            fv = (val >> 28) & 1
                        elif key == (3, 0, 4, 1, 0):
                            sp_el0 = val
                        else:
                            sysregs[key] = val
                            if key == (3, 0, 1, 0, 0):  # SCTLR_EL1
                                new_mmu = bool(val & 1)
                                if new_mmu != mmu_on:
                                    mmu_on = new_mmu
                                    tlb.clear()
                                    print(f"\n[MMU] {'ENABLED' if mmu_on else 'DISABLED'} @ step={steps} pc=0x{pc:X} SCTLR=0x{val:X} TTBR0=0x{sysregs[(3,0,2,0,0)]:X} TTBR1=0x{sysregs[(3,0,2,0,1)]:X} TCR=0x{sysregs[(3,0,2,0,2)]:X}")
                            elif key in ((3, 0, 2, 0, 0), (3, 0, 2, 0, 1), (3, 0, 2, 0, 2)):
                                tlb.clear()
                elif op0 == 1:  # SYS / SYSL
                    if L == 0:
                        if crn == 8:  # TLBI
                            tlb.clear()
                        elif crn == 7 and op1 == 3 and crm == 4 and op2 == 1:  # DC ZVA
                            base = r_reg(rt, 1) & ~63
                            for off in range(0, 64, 8):
                                mem_write(base + off, 0, 8)
                        # Other DC / IC ops: NOP
                    else:
                        w_reg(rt, 0, 1)
                elif op0 == 0 and crn == 2 and op1 == 3 and rt == 31:  # HINT (incl. BTI, PACIASP, WFI)
                    if (crm, op2) == (0, 3):  # WFI
                        wfi_hit = True
                elif op0 == 0 and crn == 3 and op1 == 3:  # DSB / DMB / ISB / CLREX
                    if op2 == 2:
                        excl_addr = -1
                elif op0 == 0 and crn == 4 and L == 0:  # MSR (immediate)
                    if (op1, op2) == (0, 5):
                        spsel = crm & 1
                    elif (op1, op2) == (3, 6):
                        daif |= (crm & 0xF) << 6
                    elif (op1, op2) == (3, 7):
                        daif &= ~((crm & 0xF) << 6)
                else:
                    raise RuntimeError(f"Unimpl SYS 0x{w:08X}")
            elif (w & 0xFFE0FC00) == 0xD4000000:  # SVC / HVC / SMC / BRK
                op = (w >> 21) & 3
                ll = w & 3
                if op == 0 and ll == 2:  # HVC (PSCI)
                    fn_id = regs[0]
                    if fn_id == 0x84000000:  # PSCI_VERSION
                        regs[0] = 0x00010000
                    elif fn_id in (0x8400000A,):  # PSCI_FEATURES
                        regs[0] = 0xFFFFFFFF  # NOT_SUPPORTED
                    elif fn_id in (0x84000008, 0x84000009):  # SYSTEM_OFF / RESET
                        reason = f"PSCI {'OFF' if fn_id == 0x84000008 else 'RESET'}"
                        break
                    else:
                        print(f"\n[HVC] fn=0x{fn_id:X} x1=0x{regs[1]:X} -> -1")
                        regs[0] = M64
                else:
                    raise RuntimeError(f"Exception insn 0x{w:08X} (op={op}, ll={ll}, imm=0x{(w>>5)&0xFFFF:X})")
            elif w in (0xD69F03E0,):  # ERET
                next_pc = sysregs[(3, 0, 4, 0, 1)]
            elif (w & 0xFFFFF000) == 0xD5032000:
                pass
            else:
                raise RuntimeError(f"Unimpl branch/sys 0x{w:08X}")

        # --- Data Processing (Immediate) ---
        elif top4 in (0b1000, 0b1001):
            sf = w >> 31
            bits = 64 if sf else 32
            if (w & 0x1F000000) == 0x10000000:  # ADR / ADRP
                imm = sext((((w >> 5) & 0x7FFFF) << 2) | ((w >> 29) & 3), 21)
                if sf:
                    w_reg(w & 0x1F, (pc & ~0xFFF) + (imm << 12), 1)
                else:
                    w_reg(w & 0x1F, pc + imm, 1)
            elif (w & 0x1F000000) == 0x11000000:  # ADD/ADDS/SUB/SUBS (imm)
                op = (w >> 30) & 1
                s = (w >> 29) & 1
                imm = ((w >> 10) & 0xFFF) << (12 if ((w >> 22) & 1) else 0)
                rn_v = r_reg((w >> 5) & 0x1F, sf, True)
                mask = M64 if sf else M32
                res = add_carry(rn_v, (~imm & mask) if op else imm, op, bits, bool(s))
                w_reg(w & 0x1F, res, sf, not s)
            elif (w & 0x1F800000) == 0x12000000:  # Logical (imm)
                opc = (w >> 29) & 3
                N = (w >> 22) & 1
                immr = (w >> 16) & 0x3F
                imms = (w >> 10) & 0x3F
                imm, _ = decode_bit_masks(N, imms, immr, bits)
                rn_v = r_reg((w >> 5) & 0x1F, sf, False)
                if opc == 0:
                    res = rn_v & imm
                elif opc == 1:
                    res = rn_v | imm
                elif opc == 2:
                    res = rn_v ^ imm
                else:
                    res = rn_v & imm
                    fn = (res >> (bits - 1)) & 1
                    fz = 1 if res == 0 else 0
                    fc = fv = 0
                w_reg(w & 0x1F, res, sf, opc != 3)
            elif (w & 0x1F800000) == 0x12800000:  # MOVN / MOVZ / MOVK
                opc = (w >> 29) & 3
                hw = (w >> 21) & 3
                imm16 = (w >> 5) & 0xFFFF
                sh = hw * 16
                mask = M64 if sf else M32
                rd = w & 0x1F
                if opc == 0:
                    res = (~(imm16 << sh)) & mask
                elif opc == 2:
                    res = (imm16 << sh) & mask
                elif opc == 3:
                    old = r_reg(rd, sf, False)
                    res = (old & ~(0xFFFF << sh)) | (imm16 << sh)
                else:
                    raise RuntimeError(f"Unimpl move wide 0x{w:08X}")
                w_reg(rd, res, sf, False)
            elif (w & 0x1F800000) == 0x13000000:  # SBFM / BFM / UBFM
                opc = (w >> 29) & 3
                N = (w >> 22) & 1
                immr = (w >> 16) & 0x3F
                imms = (w >> 10) & 0x3F
                rd = w & 0x1F
                src = r_reg((w >> 5) & 0x1F, sf, False)
                wmask, tmask = decode_bit_masks(N, imms, immr, bits)
                src_r = ror(src, immr & (bits - 1), bits)
                if opc == 0:  # SBFM
                    top_b = (src >> (imms & (bits - 1))) & 1
                    top_m = (M64 if sf else M32) if top_b else 0
                    res = (top_m & ~tmask) | (src_r & wmask & tmask)
                elif opc == 1:  # BFM
                    dst = r_reg(rd, sf, False)
                    bot = (dst & ~wmask) | (src_r & wmask)
                    res = (dst & ~tmask) | (bot & tmask)
                elif opc == 2:  # UBFM
                    res = (src_r & wmask) & tmask
                else:
                    raise RuntimeError(f"Unimpl bitfield 0x{w:08X}")
                w_reg(rd, res, sf, False)
            elif (w & 0x1F800000) == 0x13800000:  # EXTR
                imms = (w >> 10) & 0x3F
                rn_v = r_reg((w >> 5) & 0x1F, sf, False)
                rm_v = r_reg((w >> 16) & 0x1F, sf, False)
                res = ((rn_v << bits) | rm_v) >> imms
                w_reg(w & 0x1F, res, sf, False)
            else:
                raise RuntimeError(f"Unimpl DP-imm 0x{w:08X}")

        # --- Data Processing (Register) ---
        elif top4 in (0b0101, 0b1101):
            sf = w >> 31
            bits = 64 if sf else 32
            mask = M64 if sf else M32
            rd = w & 0x1F
            rn = (w >> 5) & 0x1F
            rm = (w >> 16) & 0x1F
            if (w & 0x1F000000) == 0x0A000000:  # Logical (shifted reg)
                opc = (w >> 29) & 3
                stype = (w >> 22) & 3
                inv = (w >> 21) & 1
                amt = (w >> 10) & 0x3F
                op1 = r_reg(rn, sf)
                op2 = shift_val(r_reg(rm, sf), stype, amt, bits)
                if inv:
                    op2 = (~op2) & mask
                if opc == 0:
                    res = op1 & op2
                elif opc == 1:
                    res = op1 | op2
                elif opc == 2:
                    res = op1 ^ op2
                else:
                    res = op1 & op2
                    fn = (res >> (bits - 1)) & 1
                    fz = 1 if res == 0 else 0
                    fc = fv = 0
                w_reg(rd, res, sf)
            elif (w & 0x1F200000) == 0x0B000000:  # Add/Sub (shifted reg)
                op = (w >> 30) & 1
                s = (w >> 29) & 1
                stype = (w >> 22) & 3
                amt = (w >> 10) & 0x3F
                op1 = r_reg(rn, sf)
                op2 = shift_val(r_reg(rm, sf), stype, amt, bits)
                res = add_carry(op1, (~op2 & mask) if op else op2, op, bits, bool(s))
                w_reg(rd, res, sf)
            elif (w & 0x1F200000) == 0x0B200000:  # Add/Sub (extended reg)
                op = (w >> 30) & 1
                s = (w >> 29) & 1
                opt = (w >> 13) & 7
                sh = (w >> 10) & 7
                op1 = r_reg(rn, sf, True)
                op2 = extend_val(r_reg(rm, 1), opt, sh, bits)
                res = add_carry(op1, (~op2 & mask) if op else op2, op, bits, bool(s))
                w_reg(rd, res, sf, not s)
            elif (w & 0x1FE00000) == 0x1A000000:  # ADC / ADCS / SBC / SBCS
                op = (w >> 30) & 1
                s = (w >> 29) & 1
                op1 = r_reg(rn, sf)
                op2 = r_reg(rm, sf)
                res = add_carry(op1, (~op2 & mask) if op else op2, fc, bits, bool(s))
                w_reg(rd, res, sf)
            elif (w & 0x1FE00400) == 0x1A400000:  # CCMN / CCMP (reg & imm)
                op = (w >> 30) & 1
                cond = (w >> 12) & 0xF
                nzcv = w & 0xF
                if cond_ok(cond):
                    op1 = r_reg(rn, sf)
                    op2 = rm if ((w >> 11) & 1) else r_reg(rm, sf)
                    add_carry(op1, (~op2 & mask) if op else op2, op, bits, True)
                else:
                    fn, fz, fc, fv = (nzcv >> 3) & 1, (nzcv >> 2) & 1, (nzcv >> 1) & 1, nzcv & 1
            elif (w & 0x1FE00000) == 0x1A800000:  # Conditional Select
                op = (w >> 30) & 1
                op2_c = (w >> 10) & 3
                cond = (w >> 12) & 0xF
                if cond_ok(cond):
                    res = r_reg(rn, sf)
                else:
                    v = r_reg(rm, sf)
                    if op == 0 and op2_c == 0:
                        res = v
                    elif op == 0 and op2_c == 1:
                        res = (v + 1) & mask
                    elif op == 1 and op2_c == 0:
                        res = (~v) & mask
                    else:
                        res = (-v) & mask
                w_reg(rd, res, sf)
            elif (w & 0x1FE00000) == 0x1AC00000:  # Data-proc 1-src / 2-src
                s = (w >> 29) & 1
                opcode = (w >> 10) & 0x3F
                a = r_reg(rn, sf)
                if (w >> 30) & 1:  # 1-source
                    if opcode == 0:  # RBIT
                        res = int(f"{a:0{bits}b}"[::-1], 2)
                    elif opcode == 1:  # REV16
                        res = 0
                        for i in range(0, bits, 16):
                            h = (a >> i) & 0xFFFF
                            res |= (((h & 0xFF) << 8) | (h >> 8)) << i
                    elif opcode == 2:
                        if sf:  # REV32
                            lo = int.from_bytes((a & M32).to_bytes(4, "little"), "big")
                            hi = int.from_bytes((a >> 32).to_bytes(4, "little"), "big")
                            res = (hi << 32) | lo
                        else:  # REV (32)
                            res = int.from_bytes(a.to_bytes(4, "little"), "big")
                    elif opcode == 3:  # REV (64)
                        res = int.from_bytes(a.to_bytes(8, "little"), "big")
                    elif opcode == 4:  # CLZ
                        res = bits - a.bit_length()
                    elif opcode == 5:  # CLS
                        sign = (a >> (bits - 1)) & 1
                        x = ((~a) & mask) if sign else a
                        res = max(0, bits - 1 - x.bit_length())
                    else:
                        raise RuntimeError(f"Unimpl DP1 op2={rm} op={opcode} 0x{w:08X}")
                else:  # 2-source
                    b = r_reg(rm, sf)
                    if opcode == 2:  # UDIV
                        res = (a // b) if b else 0
                    elif opcode == 3:  # SDIV
                        if b == 0:
                            res = 0
                        else:
                            sa, sb = sext(a, bits), sext(b, bits)
                            q = abs(sa) // abs(sb)
                            if (sa < 0) ^ (sb < 0):
                                q = -q
                            res = q & mask
                    elif opcode == 8:  # LSLV
                        res = (a << (b & (bits - 1))) & mask
                    elif opcode == 9:  # LSRV
                        res = a >> (b & (bits - 1))
                    elif opcode == 10:  # ASRV
                        res = (sext(a, bits) >> (b & (bits - 1))) & mask
                    elif opcode == 11:  # RORV
                        res = ror(a, b & (bits - 1), bits)
                    else:
                        raise RuntimeError(f"Unimpl DP2 op={opcode} 0x{w:08X}")
                w_reg(rd, res, sf)
            elif (w & 0x1F000000) == 0x1B000000:  # Data-proc 3-source
                op31 = (w >> 21) & 7
                o0 = (w >> 15) & 1
                ra = (w >> 10) & 0x1F
                a, b, c = r_reg(rn, sf), r_reg(rm, sf), r_reg(ra, sf)
                if op31 == 0:
                    res = (c - a * b) if o0 else (c + a * b)
                elif op31 == 1:
                    res = (r_reg(ra, 1) - sext(a & M32, 32) * sext(b & M32, 32)) if o0 else (r_reg(ra, 1) + sext(a & M32, 32) * sext(b & M32, 32))
                elif op31 == 2:
                    res = (sext(a, 64) * sext(b, 64)) >> 64
                elif op31 == 5:
                    res = (r_reg(ra, 1) - (a & M32) * (b & M32)) if o0 else (r_reg(ra, 1) + (a & M32) * (b & M32))
                elif op31 == 6:
                    res = (a * b) >> 64
                else:
                    raise RuntimeError(f"Unimpl DP3 0x{w:08X}")
                w_reg(rd, res, 1 if op31 in (1, 2, 5, 6) else sf)
            else:
                raise RuntimeError(f"Unimpl DP-reg 0x{w:08X}")

        # --- Loads and Stores ---
        elif (top4 & 0b0101) == 0b0100:
            rt = w & 0x1F
            rn = (w >> 5) & 0x1F
            if (w & 0x3B000000) == 0x18000000:  # Load register literal
                opc = (w >> 30) & 3
                is_v = (w >> 26) & 1
                addr = (pc + (sext((w >> 5) & 0x7FFFF, 19) << 2)) & M64
                if is_v:
                    nb = 4 << opc
                    vregs[rt] = mem_read(addr, nb)
                elif opc == 3:  # PRFM
                    pass
                elif opc == 2:  # LDRSW
                    w_reg(rt, sext(mem_read(addr, 4), 32), 1)
                else:
                    nb = 4 if opc == 0 else 8
                    w_reg(rt, mem_read(addr, nb), opc == 1)
            elif (w & 0x3A000000) == 0x28000000:  # Load/Store pair
                opc = (w >> 30) & 3
                is_v = (w >> 26) & 1
                mode = (w >> 23) & 3
                is_ld = (w >> 22) & 1
                rt2 = (w >> 10) & 0x1F
                imm7 = sext((w >> 15) & 0x7F, 7)
                nb = (4 << opc) if is_v else (8 if (opc & 2) else 4)
                off = imm7 * nb
                base = r_reg(rn, 1, True)
                addr = base if mode == 1 else (base + off) & M64
                if is_ld:
                    v1 = mem_read(addr, nb)
                    v2 = mem_read((addr + nb) & M64, nb)
                    if is_v:
                        vregs[rt] = v1
                        vregs[rt2] = v2
                    elif opc == 1:
                        w_reg(rt, sext(v1, 32), 1)
                        w_reg(rt2, sext(v2, 32), 1)
                    else:
                        w_reg(rt, v1, opc == 2)
                        w_reg(rt2, v2, opc == 2)
                else:
                    if is_v:
                        mem_write(addr, vregs[rt], nb)
                        mem_write((addr + nb) & M64, vregs[rt2], nb)
                    else:
                        mem_write(addr, r_reg(rt, opc == 2), nb)
                        mem_write((addr + nb) & M64, r_reg(rt2, opc == 2), nb)
                if mode in (1, 3):
                    w_reg(rn, (base + off) & M64, 1, True)
            elif (w & 0x3F000000) == 0x08000000:  # Load/Store exclusive & ordered
                sz = (w >> 30) & 3
                nb = 1 << sz
                o2 = (w >> 23) & 1
                is_ld = (w >> 22) & 1
                o1 = (w >> 21) & 1
                rs = (w >> 16) & 0x1F
                rt2 = (w >> 10) & 0x1F
                addr = r_reg(rn, 1, True)
                if o1 == 0 and o2 == 0:  # STXR / LDXR
                    if is_ld:
                        excl_addr = addr
                        w_reg(rt, mem_read(addr, nb), sz == 3)
                    else:
                        if excl_addr == addr:
                            mem_write(addr, r_reg(rt, sz == 3), nb)
                            w_reg(rs, 0, 0)
                        else:
                            w_reg(rs, 1, 0)
                        excl_addr = -1
                elif o1 == 1 and o2 == 0:  # STXP / LDXP
                    nb = 4 if sz == 2 else 8
                    if is_ld:
                        excl_addr = addr
                        w_reg(rt, mem_read(addr, nb), sz == 3)
                        w_reg(rt2, mem_read(addr + nb, nb), sz == 3)
                    else:
                        if excl_addr == addr:
                            mem_write(addr, r_reg(rt, sz == 3), nb)
                            mem_write(addr + nb, r_reg(rt2, sz == 3), nb)
                            w_reg(rs, 0, 0)
                        else:
                            w_reg(rs, 1, 0)
                        excl_addr = -1
                elif o1 == 0 and o2 == 1:  # STLR / LDAR / STLXR / LDAXR
                    if rs == 31 and is_ld:
                        w_reg(rt, mem_read(addr, nb), sz == 3)
                    elif rs == 31 and not is_ld:
                        mem_write(addr, r_reg(rt, sz == 3), nb)
                    elif is_ld:
                        excl_addr = addr
                        w_reg(rt, mem_read(addr, nb), sz == 3)
                    else:
                        if excl_addr == addr:
                            mem_write(addr, r_reg(rt, sz == 3), nb)
                            w_reg(rs, 0, 0)
                        else:
                            w_reg(rs, 1, 0)
                        excl_addr = -1
                else:
                    raise RuntimeError(f"Unimpl excl 0x{w:08X}")
            elif (w & 0x3B000000) == 0x39000000:  # Unsigned offset
                sz = (w >> 30) & 3
                is_v = (w >> 26) & 1
                opc = (w >> 22) & 3
                if is_v and sz == 0 and opc >= 2:
                    nb = 16
                    is_ld = (opc & 1) == 1
                else:
                    nb = 1 << sz
                    is_ld = opc != 0
                off = ((w >> 10) & 0xFFF) * nb
                addr = (r_reg(rn, 1, True) + off) & M64
                if is_v:
                    if is_ld:
                        vregs[rt] = mem_read(addr, nb)
                    else:
                        mem_write(addr, vregs[rt], nb)
                elif opc == 0:
                    mem_write(addr, r_reg(rt, sz == 3), nb)
                elif opc == 1:
                    w_reg(rt, mem_read(addr, nb), sz == 3)
                elif sz == 3 and opc == 2:  # PRFM
                    pass
                else:  # LDRSB / LDRSH / LDRSW
                    v = mem_read(addr, nb)
                    w_reg(rt, sext(v, nb * 8), opc == 2)
            elif (w & 0x3B200000) == 0x38000000 or (w & 0x3B200C00) == 0x38200800:
                sz = (w >> 30) & 3
                is_v = (w >> 26) & 1
                opc = (w >> 22) & 3
                if is_v and sz == 0 and opc >= 2:
                    nb = 16
                    is_ld = (opc & 1) == 1
                    scale = 4
                else:
                    nb = 1 << sz
                    is_ld = opc != 0
                    scale = sz
                base = r_reg(rn, 1, True)
                wb = False
                if (w >> 21) & 1:  # Register offset
                    rm = (w >> 16) & 0x1F
                    opt = (w >> 13) & 7
                    s_bit = (w >> 12) & 1
                    off = extend_val(r_reg(rm, 1), opt, scale if s_bit else 0, 64)
                    addr = (base + off) & M64
                else:
                    mode = (w >> 10) & 3
                    imm9 = sext((w >> 12) & 0x1FF, 9)
                    if mode == 1:  # post
                        addr = base
                        wb = True
                    elif mode == 3:  # pre
                        addr = (base + imm9) & M64
                        wb = True
                    else:  # unscaled / unpriv
                        addr = (base + imm9) & M64
                if is_v:
                    if is_ld:
                        vregs[rt] = mem_read(addr, nb)
                    else:
                        mem_write(addr, vregs[rt], nb)
                elif opc == 0:
                    mem_write(addr, r_reg(rt, sz == 3), nb)
                elif opc == 1:
                    w_reg(rt, mem_read(addr, nb), sz == 3)
                elif sz == 3 and opc == 2:  # PRFM
                    pass
                else:
                    v = mem_read(addr, nb)
                    w_reg(rt, sext(v, nb * 8), opc == 2)
                if wb:
                    w_reg(rn, (base + imm9) & M64, 1, True)
            else:
                raise RuntimeError(f"Unimpl load/store 0x{w:08X}")
        else:
            raise RuntimeError(f"Unimpl insn 0x{w:08X}")

        if wfi_hit:
            wfi_streak += 1
            if wfi_streak >= 16:
                reason = "WFI idle halt"
                break
        else:
            wfi_streak = 0

        pc = next_pc

except Exception as e:
    reason = f"ERROR: {e}"

dt = time.time() - t0
dump_state(reason)
print(f"Elapsed: {dt:.2f}s ({steps / max(dt, 1e-6):,.0f} steps/s)")
