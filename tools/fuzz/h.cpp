#define AEOT_WASM
#define main vb_main_unused
#include "virt_boot_wasm.cpp"
#undef main
extern "C" {
// in: w, x[31], sp, nzcv, v[64 u64 = 32 regs lo,hi]; out: same state + status
int run1(uint32_t w, uint64_t* x, uint64_t* spp, uint32_t* nzcv, uint64_t* v) {
    static bool inited=true;
    if(!inited){ aeot_init(0); inited=true; }
    for(int i=0;i<31;i++) regs[i]=x[i];
    for(int i=0;i<32;i++){ vregs[i].lo=v[2*i]; vregs[i].hi=v[2*i+1]; }
    spsel=1; sp_el1=*spp; fn=(*nzcv>>3)&1; fz=(*nzcv>>2)&1; fc=(*nzcv>>1)&1; fv=*nzcv&1;
    pc=RAM_BASE; uint32_t ww=w; std::memcpy(ram.data(),&ww,4);
    std::string r; int rc=0;
    try { rc=aeot_step_once(r); } catch(...) { return -1; }
    if(pc!=RAM_BASE+4) return -2;
    for(int i=0;i<31;i++) x[i]=regs[i];
    for(int i=0;i<32;i++){ v[2*i]=vregs[i].lo; v[2*i+1]=vregs[i].hi; }
    *spp=sp_el1; *nzcv=(fn<<3)|(fz<<2)|(fc<<1)|fv;
    return 0;
}
}
extern "C" {
int run2(uint32_t w, uint64_t* x, uint64_t* spp, uint32_t* nzcv, uint64_t* v, uint8_t* mem, uint32_t memoff, uint32_t memlen) {
    { static bool i2=false; if(!i2){ aeot_init(0); i2=true; } } std::memcpy(ram.data()+memoff, mem, memlen);
    int rc = run1(w,x,spp,nzcv,v);
    if(rc) return rc;
    std::memcpy(mem, ram.data()+memoff, memlen);
    return 0;
}
}
