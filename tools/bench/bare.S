.section .text.start
.global _start
_start:
  ldr x0, =0x00FF
  msr mair_el1, x0
  adrp x0, table
  msr ttbr0_el1, x0
  ldr x0, =0x00800019          // T0SZ=25, 4K, TTBR1 walks off
  msr tcr_el1, x0
  isb
  mrs x0, sctlr_el1
  orr x0, x0, #1
  orr x0, x0, #(1<<2)
  orr x0, x0, #(1<<12)
  msr sctlr_el1, x0
  isb
  mov x0, #(3<<20)
  msr cpacr_el1, x0
  isb
  ldr x0, =0x58000000
  mov sp, x0
  bl cmain
.section .data
.balign 4096
table:
  .quad 0x00000000 + 0x405     // device, attr1
  .quad 0x40000000 + 0x401     // normal, attr0
  .zero 4080
