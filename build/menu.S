// Copyright (c) 2026 lumix-s9kit contributors
// SPDX-License-Identifier: MIT
// Five rows in the camera's own photo menu. build_menu.py fills in the upper-case placeholders and assembles this file.
// Switching a feature = one byte store plus at most two 8-byte pointer stores; the stock tables are never edited.
// Rows 4 and 5 (gyro log, 3K 60p) only set a byte for the video part from the SD card; they stay off until it is loaded.
// state: + 0 RAW, + 1 bracketing, + 2 JPEG, + 4 gyro, + 5 60p, + 6 video part loaded, + 8 RAW in use, + 9 rows may be put back.
    .equ UIROW, 0x116527a22          // +0 current row id, +2 selected option value
    .equ FIRST, 0x301
    .equ NROW, 5
    .equ WRITE_FILE, 0x11CB245C0     // stock: (name, buffer, bytes) -> bytes written; creates or replaces the file
    .equ CARD_READ, 0x11CB246A0      // stock: (name, buffer, max) -> bytes read
    .equ POST_JOB, 0x11CBE9810       // stock: (function, argument, callback or 0, pointer to 0) -> 0 = queued for a worker task
    .equ DELAY, 0x11C337B9C          // stock: (milliseconds)
    .equ LOADED, 6
    .equ SAVE, 16                    // state + 16: saving on (set by the SD card loader only), + 17: not saved yet, + 18: job queued
    .equ REFS, 0x116832950           // stock: use count of every picture record, ids 0-0xff
    .macro BUSY p,e,t,u              // flags ne if any still picture record is in use; clobbers the four registers
    ldr \p, =REFS
    add \e, \p, #0x100
    mov \u, #0
9:  ldr \t, [\p], #8
    orr \u, \u, \t
    cmp \p, \e
    b.lo 9b
    cmp \u, #0
    .endm
    .macro PLACE r                   // row 0.. -> its state byte: rows 3 and 4 are at + 4 and + 5. Flags lo: a photo row
    cmp \r, #3
    cinc \r, \r, hs
    .endm
    .text
    .balign 64
// --- cache sync, run from the console through the pmu_off slot. Touches no memory contents. Returns 0.
sync: adr x0, ranges
1:  ldp x1, x2, [x0], #16
    cbz x1, 3f
2:  dc cvau, x1
    add x1, x1, #64
    cmp x1, x2
    b.lo 2b
    b 1b
3:  dsb ish
    ic ialluis
    dsb ish
    isb
    mov w0, #0
    ret
// --- commit: replaces bl 0x11c60e3c0 at 0x11c58c58c
commit:
    ldr x9, =UIROW
    ldrh w10, [x9]
    sub w11, w10, #FIRST
    cmp w11, #NROW-1
    b.hi 1f
    ldrh w12, [x9, #2]
    cmp w12, #1
    b.hi 1f
    BUSY x13, x14, x15, x16          // a picture is still being processed: keep the old value
    b.ne 1f
    adr x13, state
    PLACE w11
    b.lo 6f
    ldrb w14, [x13, #LOADED]
    cbz w14, 1f                      // no video part: stay off
6:  ldrb w15, [x13, w11, uxtw]
    strb w12, [x13, w11, uxtw]
    eor w15, w15, w12                // not 0: changed
    adr x14, ptrs                    // apply rows 1.. : {row, site, off, on}
2:  ldp x9, x10, [x14], #32
    cbz x10, 3f
    ldp x11, x12, [x14, #-16]
    ldrb w9, [x13, x9]
    cmp w9, #0
    csel x11, x12, x11, ne
    str x11, [x10]
    b 2b
3:  ldrb w9, [x13, #SAVE]
    cbz w9, 1f
    ldrb w9, [x13, #SAVE+1]
    orr w15, w15, w9
    cbz w15, 1f
    mov w9, #1
    dmb ish                          // a running job must see the new value once it sees the flag
    strb w9, [x13, #SAVE+1]
    dmb ish
    add x14, x13, #SAVE+2
4:  ldaxrb w10, [x14]
    cbnz w10, 1f                     // the queued job will see the new value
    stlxrb w11, w9, [x14]
    cbnz w11, 4b
    stp x29, x30, [sp, #-0x60]!      // the replaced call may take arguments: keep x0-x7
    stp x0, x1, [sp, #0x10]
    stp x2, x3, [sp, #0x20]
    stp x4, x5, [sp, #0x30]
    stp x6, x7, [sp, #0x40]
    str xzr, [sp, #0x50]
    adr x0, saver
    mov x1, #0
    mov x2, #0
    add x3, sp, #0x50
    ldr x16, =POST_JOB
    blr x16
    cbz w0, 5f
    adr x13, state                   // queue full: the next change tries again
    strb wzr, [x13, #SAVE+2]
5:  ldp x0, x1, [sp, #0x10]
    ldp x2, x3, [sp, #0x20]
    ldp x4, x5, [sp, #0x30]
    ldp x6, x7, [sp, #0x40]
    ldp x29, x30, [sp], #0x60
1:  b X_c60e3c0
// --- job in a stock worker task: A:\S9KIT.CFG = "S9KC", state + 0..3, the same inverted, state + 4..5, the same inverted.
// Without the video part the last 4 bytes stay as they are in the file, or 0 if they are not valid. No file and a failed
// look can give the same error: only the third one in a row counts as no file.
saver:
    stp x29, x30, [sp, #-0x50]!
    stp x19, x20, [sp, #0x10]
    str x21, [sp, #0x20]
    adr x19, state
    mov w21, #0                      // the last 4 bytes; 0 = not known, a valid value is never 0
    mov w20, #6                      // no card, a locked or a full one: give up soon, the setting itself stays
1:  strb wzr, [x19, #SAVE+1]
    dmb ish
    ldr w9, [x19, #4]                // both settings and LOADED in one load: the video part may come or go at any time
    tbnz w9, #8*(LOADED-4), 6f
    cbnz w21, 7f                     // read once: a write that failed may have cut the file
    adr x0, cfg
    add x1, sp, #0x30
    mov w2, #0x20
    ldr x16, =CARD_READ
    blr x16
    tbnz w0, #31, 8f
    cmp w0, #16
    b.ne 7f
    ldr w9, [sp, #0x30]
    ldr w10, =0x434B3953
    ldr w11, [sp, #0x3c]
    cmp w9, w10
    b.ne 7f
    mvn w9, w11, lsr #16
    eor w9, w9, w11
    and w10, w11, #0xfefefefe
    orr w9, w9, w10
    tst w9, #0xffff
    csel w21, w11, wzr, eq
    b 7f
8:  cmp w20, #4                      // an error: two of the six tries go into looking again
    b.hi 9f
    b 7f
6:  and w21, w9, #0xffff
    mvn w9, w21
    bfi w21, w9, #16, #16
7:  ldr w9, =0x434B3953              // "S9KC"
    ldr w10, [x19]
    mvn w11, w10
    stp w9, w10, [sp, #0x30]
    stp w11, w21, [sp, #0x38]
    adr x0, cfg
    add x1, sp, #0x30
    mov w2, #16
    ldr x16, =WRITE_FILE
    blr x16
    cmp w0, #16
    b.eq 2f
9:  mov w9, #1
    strb w9, [x19, #SAVE+1]
    subs w20, w20, #1
    b.eq 3f
    mov w0, #100
    ldr x16, =DELAY
    blr x16
    b 1b
2:  ldrb w9, [x19, #SAVE+1]
    cbnz w9, 1b                      // changed while writing
3:  add x14, x19, #SAVE+2
    stlrb wzr, [x14]
    dmb ish
    cbz w20, 5f
    ldrb w9, [x19, #SAVE+1]
    cbz w9, 5f
    mov w9, #1                       // changed just before the flag was cleared: go on unless another job was queued
4:  ldaxrb w10, [x14]
    cbnz w10, 5f
    stlxrb w11, w9, [x14]
    cbnz w11, 4b
    b 1b
5:  mov w0, #0
    ldp x19, x20, [sp, #0x10]
    ldr x21, [sp, #0x20]
    ldp x29, x30, [sp], #0x50
    ret
cfg: .asciz "A:\\S9KIT.CFG"
    .balign 4
// --- RAW: replaces bl 0x11cc29500 at 0x11c84e408. x20 = out (index already stored), x24 = shot mode*. w0 kept
sel:
    BUSY x1, x9, x10, x11
    adr x1, state
    b.ne 2f
    ldrb w9, [x1]
    strb w9, [x1, #8]                // setting -> latch only while no picture is in the pipeline
2:  ldrb w9, [x1, #8]                // readout and storage size both follow the latch
    cbz w9, 1f
    ldr w9, [x20]
    cmp w9, #1                       // only the stock choice is replaced
    b.ne 1f
    ldrb w9, [x24, #1]
    cmp w9, #2                       // burst stays stock
    b.eq 1f
    mov w9, #3
    str w9, [x20]
1:  b X_cc29500
// --- RAW: replaces b 0x11cc29588 at 0x11cc29610. w0 = 8 or 12, already stored
size:
    cmp w0, #12
    b.ne 1f
    adr x1, state
    ldrb w1, [x1, #8]
    cbz w1, 1f
    mov w0, #14
    str w0, [sp, #0x1c]
1:  b X_cc29588
open:                                // replaces mov w0,#0 at 0x11c58e9ec
    ldr x9, =UIROW
    ldrh w10, [x9]
    sub w11, w10, #FIRST
    mov w0, #0
    cmp w11, #NROW-1
    b.hi 1f
    PLACE w11
    adr x13, state
    ldrb w0, [x13, w11, uxtw]
1:  ret
value:                               // replaces mov w1,#0xffff at 0x11e7e6c30; w0 = id-1
    sub w1, w0, #FIRST-1
    mov w0, #0xffff
    cmp w1, #NROW-1
    b.hi 1f
    PLACE w1
    adr x2, state
    ldrb w0, [x2, w1, uxtw]
1:  ret
txtp:                                // w1 = string number -> x0; uses x1-x4
    ldr x2, =0x120bad2e0
    ldrb w2, [x2]
    adr x3, txt_en
    adr x4, txt_zh
    cmp w2, #6
    csel x3, x4, x3, eq
    ldr x0, [x3, w1, uxtw #3]
    ret
str1: adr x1, state                  // first instruction of GetString 0x11e7eb200
    ldrb w2, [x1, #9]                // armed by the loader as its last step, disarmed first by restore
    cbz w2, 3f
    ldr x3, =0x10F9F6000             // the camera reloads this data at every power-on: put the rows back
    ldrh w4, [x3]
    mov w2, #0xffff
    cmp w4, w2
    b.ne 3f
    ldrb w3, [x1, #SAVE+2]           // first look after a power-on: a job cut off by the power-off is gone, save again later
    cbz w3, 1f
    strb w3, [x1, #SAVE+1]
    strb wzr, [x1, #SAVE+2]
1:  adr x1, heal
2:  ldp x3, x4, [x1], #16
    cbz x3, 3f
    dmb ish
    str x4, [x3]
    b 2b
3:  and w1, w0, #0xffff
    sub w1, w1, #SBASE
    cmp w1, #NSTR-1
    b.ls txtp
    stp x19, x20, [sp, #-0x20]!
    b X_g0
    .ltorg
    .balign 16
ptrs: .quad 1, 0x11C645CF8, 0x11D848888, brk
      .quad 2, 0x11D33A858, 0x11E5772D8, luma
      .quad 2, 0x11D33A860, 0x11E5771D8, chroma
      .quad 0, 0
ranges: .quad CAVE, bend
RANGES
      .quad 0, 0
opt: .hword 1,0x0104,0,0
     .quad 0
     .hword 0,0x0104,0,0
     .quad 0
     .hword 0xffff,0,0,0
     .quad 0
reloc: .space 144
onoff:  .hword 1,0x08bd,4,0
        .quad 0x11e9dd9f0
        .hword 0,0x24c5,4,0
        .quad 0x11e9dd9f0
        .hword 0,0x0c7a,4,0
        .quad 0x11e9dd9f0
        .hword 0,0x24c5,4,0
        .quad 0x11e9dd9f0
        .hword 0xffff,0,0,0
        .quad 0
rawopt: .hword 1,0x1a83,4,0
        .quad 0x11e9dd9f0
        .hword 0,0x24c5,4,0
        .quad 0x11e9dd9f0
        .hword 0,0x1a82,4,0
        .quad 0x11e9dd9f0
        .hword 0,0x24c5,4,0
        .quad 0x11e9dd9f0
        .hword 0xffff,0,0,0
        .quad 0
heal: THEAL
brk: TBRK
luma: TLUM
chroma: TCHR
txt_en: .quad e0,e1,e2,e3,e4,e5,e6,e7,e8,e9
txt_zh: .quad z0,z1,z2,z3,z4,z5,z6,z7,z8,z9
STRINGS
    .balign 8
bend:
