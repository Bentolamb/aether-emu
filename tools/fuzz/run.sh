# Differential test of the CPU core against qemu-aarch64. In this folder:
#   aarch64-linux-gnu-gcc -O1 -static ref.c -o ref
#   g++ -DAEOT_WASM -O2 -std=c++17 -I../.. fz.cpp -o fz && bash run.sh      (SHA/AES lines are expected)
for c in 0 1 2; do : > out$c.txt; for s in $(seq 1 16); do ./fz gen $c $s 100000 > in.bin; qemu-aarch64 -cpu cortex-a57 ./ref < in.bin > ref.bin || { echo ref-crash $c $s; continue; }; ./fz cmp in.bin ref.bin | grep -a "^DIFF\|^UNIMPL\|^SKIP" >> out$c.txt; done; echo class $c: $(grep -c ^DIFF out$c.txt) diffs $(grep -c ^UNIMPL out$c.txt) unimplemented $(grep -c ^SKIP out$c.txt) skipped; done
