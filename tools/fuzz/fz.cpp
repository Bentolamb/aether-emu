#define main unused_main
#include "virt_boot_wasm.cpp"
#undef main
#include <random>
#include <map>
struct In { uint32_t insn, nzcv; uint64_t x[29], v[64]; };
struct Out { uint32_t ok, nzcv; uint64_t x[16], v[64]; };
static std::mt19937_64 rng;
static uint64_t special(){ static const uint64_t t[]={0,0x80000000,0x7f800000,0xff800000,0x7fc00000,0x7f800001,0xffc00123,0x3f800000,0xbf000000,0x00000001,0x007fffff,0x00800000,0x7f7fffff,0x3fc00000,0x40200000,0x4f000000,0xcf000000,0x5f000000,0x4b000001,0x7e800000,0x00200000,
  0x7ff0000000000000,0xfff0000000000000,0x7ff8000000000000,0x7ff0000000000001,0x3ff0000000000000,0x8000000000000000,0x0000000000000001,0x000fffffffffffff,0x0010000000000000,0x7fefffffffffffff,0x43e0000000000000,0xc3e0000000000000,0x41e0000000000000,0x7fd0000000000000,0x4004000000000000,0xbfe0000000000000,0x7fffffff,0x80000001,0x7fff7fff80008000,0x7f807f8080807f80};
  int n=sizeof t/8; uint64_t a=t[rng()%n]; if(a<0x100000000ULL && rng()%2) a|=t[rng()%21]<<32; return a; }
static uint64_t val(){ if(rng()%3==0) return special(); switch(rng()%8){case 0:return 0;case 1:return ~0ULL;case 2:return rng()%70;
  case 3:{float f[2]={(float)(int)(rng()%200-100)/4,(float)(rng()%100000)/7};uint64_t u;memcpy(&u,f,8);return u;}
  case 4:{double d=(double)(int)(rng()%2000000-1000000)/16;uint64_t u;memcpy(&u,&d,8);return u;}
  case 5:return 0x8000000080008080ULL^(rng()&1);default:return rng();} }
static uint32_t gen(int cls){
  for(;;){ uint32_t w=(uint32_t)rng();
    if(cls==0){ w=(w&~0x1C000000u)|0x10000000u; if((w&0x1F000000u)==0x10000000u) continue; if(((w>>23)&7)>7) continue; }      // DP immediate 100x
    else if(cls==1){ w=(w&~0x0E000000u)|0x0A000000u; }                                                                            // DP register x101
    else { w=(w&~0x0E000000u)|0x0E000000u; if((w&0x0F7E0C00u)==0x0E780800u) continue; }                                                                                     // SIMD/FP x111
    w=(w&~0x1Fu)|((w&0x1F)%16);
    uint32_t rn=(w>>5)&31; w=(w&~0x3E0u)|((rn%16)<<5);
    if(cls==0 && (w&0x7FA00000u)==0x13800000u){ uint32_t rm=(w>>16)&31; if(rm==29||rm==30) w=(w&~(31u<<16))|((rm%16)<<16); }
    if(cls==1){ uint32_t rm=(w>>16)&31, ra=(w>>10)&31; if(rm==29||rm==30) w=(w&~(31u<<16))|((rm%16)<<16); if(ra==29||ra==30) w=(w&~(31u<<10))|((ra%16)<<10); }
    return w; }
}
int main(int argc,char**argv){
  if(std::string(argv[1])=="gen"){ rng.seed(atoi(argv[3])); int cls=atoi(argv[2]); for(int i=0;i<atoi(argv[4]);i++){ In in; in.insn=gen(cls); in.nzcv=rng()&15; for(auto&x:in.x)x=val(); for(auto&v:in.v)v=val(); fwrite(&in,sizeof in,1,stdout);} return 0; }
  FILE*fi=fopen(argv[2],"rb"),*fo=fopen(argv[3],"rb");
  aeot_init(0);
  In in; Out ref;
  while(fread(&in,sizeof in,1,fi)==1 && fread(&ref,sizeof ref,1,fo)==1){
    if(!ref.ok) continue;
    for(int i=0;i<31;i++)regs[i]=i<29?in.x[i]:0; for(int i=0;i<32;i++){vregs[i].lo=in.v[2*i];vregs[i].hi=in.v[2*i+1];}
    fn=in.nzcv>>3&1;fz=in.nzcv>>2&1;fc=in.nzcv>>1&1;fv=in.nzcv&1; cur_el=1; pc=RAM_BASE+0x1000; sr_vals[SR(3,0,12,0,0)]=0;
    memcpy(ram.data()+0x1000,&in.insn,4);
    std::string why; int rc=aeot_step_once(why);
    bool bad = rc!=0 || pc!=RAM_BASE+0x1004;
    if(bad){ printf("UNIMPL %08x %s\n",in.insn,why.c_str()); continue; }
    std::string d; char b[200];
    for(int i=0;i<16;i++) if(regs[i]!=ref.x[i]){ snprintf(b,sizeof b," x%d=%llx want %llx",i,(unsigned long long)regs[i],(unsigned long long)ref.x[i]); d+=b; break; }
    for(int i=0;i<32;i++) if(vregs[i].lo!=ref.v[2*i]||vregs[i].hi!=ref.v[2*i+1]){ snprintf(b,sizeof b," v%d=%016llx_%016llx want %016llx_%016llx in n=%016llx_%016llx m=%016llx_%016llx",i,(unsigned long long)vregs[i].hi,(unsigned long long)vregs[i].lo,(unsigned long long)ref.v[2*i+1],(unsigned long long)ref.v[2*i],
        (unsigned long long)in.v[2*((in.insn>>5)&31)+1],(unsigned long long)in.v[2*((in.insn>>5)&31)],(unsigned long long)in.v[2*((in.insn>>16)&31)+1],(unsigned long long)in.v[2*((in.insn>>16)&31)]); d+=b; break; }
    uint32_t nz=fn<<3|fz<<2|fc<<1|fv; if(nz!=ref.nzcv){ snprintf(b,sizeof b," nzcv=%x want %x",nz,ref.nzcv); d+=b; }
    if(!d.empty()){ bool same=fn==(in.nzcv>>3&1u)&&fz==(in.nzcv>>2&1u)&&fc==(in.nzcv>>1&1u)&&fv==(in.nzcv&1u); for(int i=0;i<31;i++) same&=regs[i]==(i<29?in.x[i]:0); for(int i=0;i<32;i++) same&=vregs[i].lo==in.v[2*i]&&vregs[i].hi==in.v[2*i+1]; printf("%s %08x%s\n",same?"SKIP":"DIFF",in.insn,d.c_str()); }
  }
}
