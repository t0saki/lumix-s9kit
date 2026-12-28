# Copyright (c) 2026 lumix-s9kit contributors
# SPDX-License-Identifier: MIT
"""Run the real 2.1 shell task (0x11CA5E3A0) in unicorn; the USB driver and RTOS calls are the only stubs."""
import sys,struct
from image import IM,q,w
from unicorn import *; from unicorn.arm64_const import *
OBJ=0x11656bea8
class Need(Exception): pass
class Shell:
    def __init__(s,busy_flag=0,drain='always',model=b'DC-S9\0',firm=b'S9___\0',poke={}):
        s.u=u=Uc(UC_ARCH_ARM64,UC_MODE_ARM); s.out=bytearray(); s.inq=bytearray(); s.drain=drain; s.dly=0; s.unk={}; s.idle=False
        # one flat map over everything, images on top
        for lo,hi in ((0x10F000000,0x113000000),(0x114000000,0x119000000),(0x11C000000,0x122000000)): u.mem_map(lo,hi-lo)
        for _,b,d in IM: u.mem_write(b,d)
        u.mem_map(0x20000000,0x200000)
        u.reg_write(UC_ARM64_REG_CPACR_EL1,3<<20)
        u.mem_write(0x10F88C020,model.ljust(32,b'\0')); u.mem_write(0x10F88C040,firm.ljust(32,b'\0'))
        u.mem_write(0x10F818004,struct.pack('<H',busy_flag)); u.mem_write(0x10F822680,b'\1\0')
        for a,v in poke.items(): u.mem_write(a,struct.pack('<Q',v))
        def ret(v): u.reg_write(UC_ARM64_REG_X0,v&0xffffffffffffffff); u.reg_write(UC_ARM64_REG_PC,u.reg_read(UC_ARM64_REG_LR))
        x=lambda i:u.reg_read(UC_ARM64_REG_X0+i)
        tgt=lambda v:((v&~0xFFF)+((((w(v)>>5)&0x7FFFF)<<2|((w(v)>>29)&3))-(1<<21 if w(v)>>23&1 else 0)<<12))+((w(v+4)>>10)&0xFFF)
        s.tgt=tgt; H={}
        def tid(): u.mem_write(x(0),struct.pack('<I',0x7D)); ret(0)
        H[0x11c336d5c]=tid
        for a in (0x11c3372a4,0x11c336c8c,0x11c336eb4,0x11c33693c,0x11c33647c,0x11c33676c,0x11c3366dc): H[a]=lambda:ret(0)
        H[0x11c3368fc]=lambda:ret(-50 if s.pend else 0)   # poll semaphore: busy while a transfer is pending
        def dly():
            s.dly+=x(0)&0xffffffff
            if s.drain!='never': s.usb()
            ret(0)
        H[0x11c337b9c]=dly
        H[0x11cb28190]=lambda:ret(0)
        H[0x11ca5a4c0]=s.ctor; s.ret=ret; s.x=x
        H[0x11f5cce60]=s.start
        H[0x11ca5a3b0]=s.getc
        H[0x11c86b180]=lambda:(u.mem_write(x(0),bytes([0xEA,7,12,28,23,0,0,0])),ret(0))
        for a,f in H.items(): u.hook_add(UC_HOOK_CODE,lambda uc,ad,sz,f:f(),f,a,a)
        u.hook_add(UC_HOOK_MEM_UNMAPPED,s.bad)
        u.reg_write(UC_ARM64_REG_SP,0x20100000); u.reg_write(UC_ARM64_REG_LR,0x20000000); s.pc=0x11ca5e3a0; s.pend=0
    def bad(s,uc,t,a,sz,v,d): print('UNMAPPED pc=%x addr=%x'%(uc.reg_read(UC_ARM64_REG_PC),a)); return False
    def ctor(s):   # 0x11CA5A4C0 field values, minus USB class registration
        u=s.u; o=OBJ; W=lambda a,f,*v:u.mem_write(a,struct.pack(f,*v))
        W(o,'<Q',q(0x11ca5a5f0)); W(o+0x18,'<QIIII',q(0x11ca5a5f8),*struct.unpack('<II',struct.pack('<Q',q(0x11ca5a600))),0,0)
        W(o+0x48,'<QIIII',q(0x11ca5a5e8),*struct.unpack('<II',struct.pack('<Q',q(0x11ca5a608))),0,0)
        W(0x11666d3a0,'<Q',o); u.mem_write(o+8,b'\1\1\1\0\1'); W(o+0x10,'<II',0xffffffff,1000); s.ret(0)
    def start(s):   # USB IN transfer
        assert not s.pend; s.pend=s.x(1)&0xffffffff; s.ptr=s.x(0); n=s.pend
        s.ret(n)
        if s.drain=='always': s.usb(True)
    def usb(s,inline=False):
        o=OBJ
        while s.pend:
            s.out+=s.u.mem_read(s.ptr,s.pend)
            size,rd,wr=struct.unpack('<III',s.u.mem_read(o+0x50,12)); rd+=s.pend; rd=0 if rd>=size else rd
            s.u.mem_write(o+0x54,struct.pack('<I',rd)); s.pend=0
            n=min((size-rd) if wr<rd else wr-rd,0x40)
            if n: s.pend=n; s.ptr=struct.unpack('<Q',s.u.mem_read(o+0x48,8))[0]+rd
    def getc(s):
        s.usb()
        if not s.inq: s.idle=True; s.u.emu_stop(); return
        s.u.mem_write(s.x(1),bytes([s.inq.pop(0)])); s.ret(1)
    def send(s,data,limit=30_000_000):
        s.inq+=data; s.idle=False; s.u.emu_start(s.pc,0x20000000,count=limit); s.pc=s.u.reg_read(UC_ARM64_REG_PC)
        if not s.idle: raise RuntimeError('stopped at %x lr %x'%(s.pc,s.u.reg_read(UC_ARM64_REG_LR)))
        o=bytes(s.out); s.out.clear(); return o
if __name__=='__main__':
    c=Shell(); print('boot',c.send(b''))
    for l in sys.argv[1:]: print(repr(l),c.send(l.encode()+b'\r'))
