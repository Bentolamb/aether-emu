import sys,random,collections,ctypes
sys.argv=['x','si','0','1']
exec(open('fz.py').read().split("cls=sys.argv[1]")[0])
from capstone import *
md=Cs(CS_ARCH_ARM64,CS_MODE_ARM)
lib.run2.argtypes=lib.run1.argtypes+[ctypes.c_char_p,ctypes.c_uint32,ctypes.c_uint32]
BASE=0x40010000; LEN=0x4000
uc.mem_map(BASE,LEN) if False else None
uc.mem_map(0x40010000,0x8000)
N=int(sys.stdin.readline()); r=random.Random(int(sys.stdin.readline()))
mis=collections.Counter(); ex={}; tot=collections.Counter(); rej=collections.Counter()
for _ in range(N):
    while True:
        w=r.getrandbits(32)
        if (w>>25)&5==4: break      # loads/stores: op0 x1x0
    ins=list(md.disasm(w.to_bytes(4,'little'),0))
    if not ins: continue
    m=ins[0].mnemonic
    mid=BASE+0x4000
    x=[]
    for i in range(31):
        c=r.random()
        if c<.5: x.append(mid+r.randrange(-64,64)*r.choice([1,2,4,8,16]))
        elif c<.7: x.append(r.randrange(-16,16)&(2**64-1))
        else: x.append(rv(r))
    sp=mid+r.randrange(-8,8)*16
    nz=r.getrandbits(4); v=[r.getrandbits(64) for _ in range(64)]
    mem=bytes(r.getrandbits(8) for _ in range(0x8000))
    uc.mem_write(BASE,mem)
    u=run_uc(w,x,sp,nz,v)
    if u is None: continue
    tot[m]+=1
    um=bytes(uc.mem_read(BASE,0x8000))
    mb=ctypes.create_string_buffer(mem,0x8000)
    xa=(ctypes.c_uint64*31)(*x); sa=ctypes.c_uint64(sp); na=ctypes.c_uint32(nz); va=(ctypes.c_uint64*64)(*v)
    open("last.txt","w").write("%08x"%w)
    rc=lib.run2(w,xa,ctypes.byref(sa),ctypes.byref(na),va,ctypes.cast(mb,ctypes.c_char_p),0x10000,0x8000)
    if rc: rej[m]+=1; ex.setdefault(m+' REJ','%08x %s %s'%(w,m,ins[0].op_str)); continue
    bad=[]
    if list(xa)!=u[0]: bad.append('x')
    if sa.value!=u[1]: bad.append('sp')
    if list(va)!=u[3]: bad.append('v')
    if mb.raw!=um: bad.append('mem')
    if bad: mis[(m,tuple(bad))]+=1; ex.setdefault((m,tuple(bad)),'%08x %s %s'%(w,m,ins[0].op_str))
print('rejected(emu fault but uc ok):',sum(rej.values()), dict(rej.most_common(12)))
for k,c in mis.most_common(40): print(c,k,ex[k])
