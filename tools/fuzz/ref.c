#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <signal.h>
#include <setjmp.h>
#include <sys/mman.h>
typedef struct { uint32_t insn, nzcv; uint64_t x[29], v[64]; } In;
typedef struct { uint32_t ok, nzcv; uint64_t x[16], v[64]; } Out;
struct Ctx { uint64_t x[29], v[64], nzcv, save[14], sp; } ctx;
extern void tramp(void); extern uint32_t slot[];
__asm__(".text\n.balign 4096\n.global tramp\ntramp:\n"
"adrp x30, ctx\nadd x30, x30, :lo12:ctx\nadd x1, x30, #752\n" /* save callee regs at ctx.save */
"ret_save:\n"
"adrp x0, saved_lr\nadd x0,x0,:lo12:saved_lr\n"
"stp x19,x20,[x1,#0]\nstp x21,x22,[x1,#16]\nstp x23,x24,[x1,#32]\nstp x25,x26,[x1,#48]\nstp x27,x28,[x1,#64]\nstr x29,[x1,#80]\n"
"stp d8,d9,[sp,#-64]!\nstp d10,d11,[sp,#16]\nstp d12,d13,[sp,#32]\nstp d14,d15,[sp,#48]\n"
"add x1, x30, #232\n"
"ldp q0,q1,[x1,#0]\nldp q2,q3,[x1,#32]\nldp q4,q5,[x1,#64]\nldp q6,q7,[x1,#96]\nldp q8,q9,[x1,#128]\nldp q10,q11,[x1,#160]\nldp q12,q13,[x1,#192]\nldp q14,q15,[x1,#224]\n"
"ldp q16,q17,[x1,#256]\nldp q18,q19,[x1,#288]\nldp q20,q21,[x1,#320]\nldp q22,q23,[x1,#352]\nldp q24,q25,[x1,#384]\nldp q26,q27,[x1,#416]\nldp q28,q29,[x1,#448]\nldp q30,q31,[x1,#480]\n"
"ldr x1,[x30,#744]\nmsr nzcv,x1\n"
"ldp x0,x1,[x30,#0]\nldp x2,x3,[x30,#16]\nldp x4,x5,[x30,#32]\nldp x6,x7,[x30,#48]\nldp x8,x9,[x30,#64]\nldp x10,x11,[x30,#80]\nldp x12,x13,[x30,#96]\nldp x14,x15,[x30,#112]\n"
"ldp x16,x17,[x30,#128]\nldp x18,x19,[x30,#144]\nldp x20,x21,[x30,#160]\nldp x22,x23,[x30,#176]\nldp x24,x25,[x30,#192]\nldp x26,x27,[x30,#208]\nldr x28,[x30,#224]\n"
".global slot\nslot:\nnop\n"
"adrp x30, ctx\nadd x30, x30, :lo12:ctx\n"
"stp x0,x1,[x30,#0]\nstp x2,x3,[x30,#16]\nstp x4,x5,[x30,#32]\nstp x6,x7,[x30,#48]\nstp x8,x9,[x30,#64]\nstp x10,x11,[x30,#80]\nstp x12,x13,[x30,#96]\nstp x14,x15,[x30,#112]\n"
"mrs x0,nzcv\nstr x0,[x30,#744]\nadd x1,x30,#232\n"
"stp q0,q1,[x1,#0]\nstp q2,q3,[x1,#32]\nstp q4,q5,[x1,#64]\nstp q6,q7,[x1,#96]\nstp q8,q9,[x1,#128]\nstp q10,q11,[x1,#160]\nstp q12,q13,[x1,#192]\nstp q14,q15,[x1,#224]\n"
"stp q16,q17,[x1,#256]\nstp q18,q19,[x1,#288]\nstp q20,q21,[x1,#320]\nstp q22,q23,[x1,#352]\nstp q24,q25,[x1,#384]\nstp q26,q27,[x1,#416]\nstp q28,q29,[x1,#448]\nstp q30,q31,[x1,#480]\n"
"ldp d8,d9,[sp]\nldp d10,d11,[sp,#16]\nldp d12,d13,[sp,#32]\nldp d14,d15,[sp,#48]\nadd sp,sp,#64\n"
"add x1,x30,#752\nldp x19,x20,[x1,#0]\nldp x21,x22,[x1,#16]\nldp x23,x24,[x1,#32]\nldp x25,x26,[x1,#48]\nldp x27,x28,[x1,#64]\nldr x29,[x1,#80]\n"
"adrp x30, saved_lr\nldr x30,[x30,:lo12:saved_lr]\nret\n.balign 4096\n");
uint64_t saved_lr;
static sigjmp_buf jb;
static void onsig(int s){ (void)s; siglongjmp(jb,1); }
__attribute__((noinline)) static void call(void){ __asm__ volatile("adr x0, 1f\nadrp x1, saved_lr\nstr x0,[x1,:lo12:saved_lr]\nb tramp\n1:\n":::"x0","x1","x2","x3","x4","x5","x6","x7","x8","x9","x10","x11","x12","x13","x14","x15","x16","x17","x18","x30","memory","cc"); }
int main(){
  mprotect((void*)tramp, 4096, PROT_READ|PROT_WRITE|PROT_EXEC);
  signal(SIGILL,onsig); signal(SIGSEGV,onsig); signal(SIGTRAP,onsig); signal(SIGBUS,onsig);
  In in; Out out;
  while(fread(&in,sizeof in,1,stdin)==1){
    memset(&out,0,sizeof out);
    memcpy(ctx.x,in.x,sizeof in.x); memcpy(ctx.v,in.v,sizeof in.v); ctx.nzcv=(uint64_t)in.nzcv<<28;
    slot[0]=in.insn; __builtin___clear_cache((char*)slot,(char*)(slot+1));
    if(!sigsetjmp(jb,1)){ call(); out.ok=1; out.nzcv=ctx.nzcv>>28; memcpy(out.x,ctx.x,sizeof out.x); memcpy(out.v,ctx.v,sizeof out.v); }
    fwrite(&out,sizeof out,1,stdout);
  }
  return 0;
}
