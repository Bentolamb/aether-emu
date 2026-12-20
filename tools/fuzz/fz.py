import ctypes,random,sys,collections
from unicorn import *
from unicorn.arm64_const import *
lib=ctypes.CDLL('./libh.so'); lib.run1.argtypes=[ctypes.c_uint32,ctypes.POINTER(ctypes.c_uint64),ctypes.POINTER(ctypes.c_uint64),ctypes.POINTER(ctypes.c_uint32),ctypes.POINTER(ctypes.c_uint64)]
uc=Uc(UC_ARCH_ARM64,UC_MODE_ARM); uc.mem_map(0x40000000,0x10000)
uc.reg_write(UC_ARM64_REG_CPACR_EL1,0x300000)
X=[getattr(__import__('unicorn.arm64_const',fromlist=['x']),'UC_ARM64_REG_X%d'%i) for i in range(31)]
Q=[getattr(__import__('unicorn.arm64_const',fromlist=['x']),'UC_ARM64_REG_Q%d'%i) for i in range(32)]
def rv(r):
    c=r.random()
    if c<.15: return 0
    if c<.25: return 0xFFFFFFFFFFFFFFFF
    if c<.35: return r.randrange(0,256)
    if c<.45: return 1<<r.randrange(64)
    if c<.5: return 0x7FFFFFFFFFFFFFFF
    return r.getrandbits(64)
def fpv(r):
    c=r.random()
    if c<.3: return r.getrandbits(64)
    # sane floats
    import struct
    f=r.choice([0.0,1.0,-1.0,2.5,3.14159,1e10,-1e-5,100.0,0.5,float('inf')])
    return struct.unpack('<Q',struct.pack('<d',f))[0] if r.random()<.5 else (struct.unpack('<I',struct.pack('<f',f))[0]|(struct.unpack('<I',struct.pack('<f',r.choice([1.5,-2.0,0.0,7.25])))[0]<<32))
def run_uc(w,x,sp,nzcv,v):
    uc.mem_write(0x40000000,w.to_bytes(4,'little'))
    for i in range(31): uc.reg_write(X[i],x[i])
    uc.reg_write(UC_ARM64_REG_SP,sp); uc.reg_write(UC_ARM64_REG_NZCV,nzcv<<28)
    for i in range(32): uc.reg_write(Q[i],v[2*i]|(v[2*i+1]<<64))
    uc.reg_write(UC_ARM64_REG_FPCR,0); 
    try: uc.emu_start(0x40000000,0x40000004,count=1)
    except UcError: return None
    if uc.reg_read(UC_ARM64_REG_PC)!=0x40000004: return None
    ox=[uc.reg_read(X[i]) for i in range(31)]; osp=uc.reg_read(UC_ARM64_REG_SP); on=(uc.reg_read(UC_ARM64_REG_NZCV)>>28)&15
    ov=[]
    for i in range(32):
        q=uc.reg_read(Q[i]); ov+= [q&(2**64-1),q>>64]
    return ox,osp,on,ov
def run_emu(w,x,sp,nzcv,v):
    xa=(ctypes.c_uint64*31)(*x); sa=ctypes.c_uint64(sp); na=ctypes.c_uint32(nzcv); va=(ctypes.c_uint64*64)(*v)
    rc=lib.run1(w,xa,ctypes.byref(sa),ctypes.byref(na),va)
    if rc: return rc
    return list(xa),sa.value,na.value,list(va)
cls=sys.argv[1]; N=int(sys.argv[2]); seed=int(sys.argv[3]) if len(sys.argv)>3 else 1
r=random.Random(seed)
def gen():
    while True:
        w=r.getrandbits(32); op0=(w>>25)&15
        if cls=='imm' and (op0 in (8,9)): return w
        if cls=='reg' and op0 in (5,13): return w
        if cls in('fp','si') and op0 in (7,15) and not (w>>24)&1: return w
        if cls=='idx' and op0 in (7,15) and (w>>24)&1 and (w>>28)&1==0: return w
mis=collections.defaultdict(list); tested=0; emu_rej=0
for _ in range(N):
    w=gen()
    x=[rv(r) for _ in range(31)]; sp=r.getrandbits(64)&~15; nz=r.getrandbits(4)
    v=[fpv(r) for _ in range(64)] if cls=='fp' else [r.getrandbits(64) for _ in range(64)]
    u=run_uc(w,x,sp,nz,v)
    if u is None: continue
    tested+=1
    e=run_emu(w,x,sp,nz,v)
    if cls=='si' and (w>>21)&1 and (w>>10)&1 and (w>>24)&0x1F==0xE and ((w>>11)&0x1F)>=0x18: continue
    key=(w>>21)&0x7FF if cls not in('fp','si','idx') else ('%02x'%((w>>24)&0xFF), (w>>21)&1, (w>>10)&0x3F if (w>>21)&1 else (w>>10)&0x7FF)
    if isinstance(e,int):
        emu_rej+=1; mis[('REJ',key)].append(w); continue
    if e[0]!=u[0] or e[1]!=u[1] or e[2]!=u[2] or e[3]!=u[3]:
        d=[]
        if e[0]!=u[0]: d.append('x')
        if e[1]!=u[1]: d.append('sp')
        if e[2]!=u[2]: d.append('nzcv')
        if e[3]!=u[3]: d.append('v')
        mis[(tuple(d),key)].append(w)
print('tested',tested,'emu_rejected',emu_rej,'mismatch classes',len(mis))
for k,ws in sorted(mis.items(),key=lambda kv:-len(kv[1]))[:2000]:
    print(k,len(ws),'e.g. %08x'%ws[0])
