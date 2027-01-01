/* Integer benchmark run bare-metal on the emulator (see tools/bench_core.js).
 * Build: aarch64-linux-gnu-gcc -O2 -ffreestanding -fno-builtin -fno-tree-vectorize -static -nostdlib
 *        -no-pie -fno-pic -mno-outline-atomics bare.S bench.c -T bare.ld -o b.elf
 *        && aarch64-linux-gnu-objcopy -O binary -R .bss b.elf ../bench.bin */
#include <stdint.h>
static uint32_t data[1 << 18];
static __attribute__((noinline)) uint32_t mix(uint32_t h, uint32_t v) {
    h ^= v; h *= 0x01000193u; return h ^ (h >> 13);
}
void cmain(void) {
    uint32_t h = 0x811c9dc5u;
    for (int i = 0; i < (1 << 18); i++) data[i] = i * 2654435761u;
    for (int round = 0; round < 60; round++)
        for (int i = 0; i < (1 << 18); i++) {
            uint32_t v = data[i];
            switch (v & 3) {
                case 0: h = mix(h, v); break;
                case 1: h += v >> 3; data[i] = h; break;
                case 2: h ^= data[(i + (h & 1023)) & ((1 << 18) - 1)]; break;
                default: h = (h << 5) - h + v; break;
            }
        }
    const char *hex = "0123456789abcdef";
    for (int i = 28; i >= 0; i -= 4) *(volatile uint32_t *)0x09000000 = hex[(h >> i) & 15];
    *(volatile uint32_t *)0x09000000 = '\n';
    register uint64_t x0 __asm__("x0") = 0x84000008; __asm__ volatile("hvc #0" :: "r"(x0));
    for (;;) __asm__ volatile("wfi");
}
