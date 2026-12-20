import sys,random,collections
cls=sys.argv[1]; N=int(sys.argv[2]); sys.argv=['x','si','0','1']
exec(open('fz.py').read().split("cls=sys.argv[1]")[0])
from capstone import *
md=Cs(CS_ARCH_ARM64,CS_MODE_ARM)
r=random.Random(int(sys.argv[2]) if False else 77)
cnt=collections.Counter(); tot=collections.Counter(); ex={}
for _ in range(N):
    while True:
        w=r.getrandbits(32); op0=(w>>25)&15
        if cls=='simd' and op0 in (7,15): break
        if cls=='int' and op0 in (5,13,8,9): break
    x=[rv(r) for _ in range(31)]; v=[fpv(r) if r.random()<.5 else r.getrandbits(64) for _ in range(64)]; nz=r.getrandbits(4)
    u=run_uc(w,x,0x1000,nz,v)
    if u is None: continue
    ins=list(md.disasm(w.to_bytes(4,'little'),0))
    if not ins: continue
    m=ins[0].mnemonic; tot[m]+=1
    e=run_emu(w,x,0x1000,nz,v)
    if isinstance(e,int): cnt[m+' (REJECT)']+=1; continue
    unchanged = e[0]==x and e[2]==nz and e[3]==v and e[1]==0x1000
    changed_uc = not (u[0]==x and u[2]==nz and u[3]==v and u[1]==0x1000)
    if unchanged and changed_uc:
        cnt[m]+=1; ex.setdefault(m,'%08x %s %s'%(w,m,ins[0].op_str))
for m,c in cnt.most_common(): print('%s: %d/%d  e.g. %s'%(m,c,tot[m.split(' ')[0]],ex.get(m,'')))
