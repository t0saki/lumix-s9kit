// Copyright (c) 2026 lumix-s9kit contributors
// SPDX-License-Identifier: MIT
// S9AUTO.BIN: puts the camera menu into RAM at power-on, called by an SD autostart base that the owner has installed.
// Called with w0 = phase, x1 = context. Reads A:\S9KIT.DAT, checks everything, then writes. RAM only.
// Any mismatch, a missing file or a menu that is already there: nothing is written and the camera starts as usual.
// S9KIT.DAT: magic, payload bytes, FNV-1a of the payload, firmware | blob address (8), blob bytes, record count |
//            blob, then records {address, old, new, flags}. Flags: 1 = only look, before writing; 2 = sync caches first;
//            4, with 1: old = length and new = FNV-1a of a stock table; 8: the three on/off bytes, taken from S9KIT.CFG if
//            that is valid; 16: only if on/off byte (flags >> 8) is 1, else the old value stays.
// S9KIT.CFG, written by the menu: "S9KC", on/off bytes, the same inverted, then gyro, 60p and these two inverted. The last four
//            are only for the video part (video_start.S); here they do not count.
// Then, whatever became of the menu, the video part: A:\S9KVID.DAT is read straight into the logger's own memory, checked, and
// its start routine called (video_start.S). Needs stock hook words and unused memory; else nothing is written.
// S9KVID.DAT: "S9KV", bytes behind the header, their FNV-1a, firmware, offset of the start routine, of the blob, blob bytes,
//             flags | start routine | words to check | blob.
// Returns w0 = result of the menu, w1 = result of the video part: 0 = loaded, 2 = a hook word is not stock, 3 = the memory
// is in use, 4 = no or a bad file, 5-7 from the start routine.
    .equ CARD_READ, 0x11CB246A0       // stock: (name, buffer, max) -> bytes read
    .equ ALLOC, 0x11CA5EEE0
    .equ FREE, 0x11CA5EF00
    .equ DELAY, 0x11C337B9C           // stock: (milliseconds)
    .equ SCREEN, 0x10FA3C512          // number of the screen shown
    .equ TABLE, 0x116527A30           // the table the camera menu used last
    .equ MOVED, 0x10F9F6010           // the table whose start becomes our rows
    .equ PICTURES, 0x116832950        // use counts of still pictures, 256 bytes
    .equ ARM, 0x11C339109             // 1 = the menu may put its own rows back
    .equ SIZE, 0x1800
    .equ TRIES, 200                   // x 50 ms
    .equ SCHED, 0x11CAABE30           // hook words of the video part
    .equ LIVE, 0x11C43D3F0
    .equ FRAME, 0x11EE2AEF0           // in P09, may not be loaded yet
    .equ MEM, 0x11E5B6000             // memory of the logger: blob,
    .equ VFILE, 0x11E5B9000           // the file, later its text buffer,
    .equ MARK, 0x11E5C0FF0            // our mark,
    .equ MEM_END, 0x11E676000         // samples up to here
    .equ VSIZE, 0x4000
    .macro CALL f
    ldr x16, =\f
    blr x16
    .endm
    .text
entry:
    stp x29, x30, [sp, #-0x60]!
    mov x29, sp
    stp x19, x20, [sp, #0x10]
    stp x21, x22, [sp, #0x20]
    stp x23, x24, [sp, #0x30]
    stp x25, x26, [sp, #0x40]
    stp x27, x28, [sp, #0x50]
    mov w27, #1                      // the same for the video part
    mov w28, #1                      // result: 0 = menu loaded, else the step that stopped
    cmp w0, #2
    b.ne out
    cbz x1, out
    mov w28, #3
    mov w0, #SIZE + 0x40
    CALL ALLOC
    cbz x0, video
    mov x19, x0
// --- read and check the file
    mov w28, #4
    adr x0, name
    mov x1, x19
    mov w2, #SIZE
    CALL CARD_READ
    cmp w0, #0x20
    b.le free
    ldp w1, w2, [x19]
    ldp w3, w4, [x19, #8]
    ldr w5, =0x544B3953              // "S9KT"
    cmp w1, w5
    b.ne free
    cmp w4, #0x210
    b.ne free
    add w5, w2, #0x20
    cmp w0, w5
    b.ne free
    add x6, x19, #0x20
    add x7, x6, w2, uxtw
    bl hash
    cmp w8, w3
    b.ne free
    ldr x20, [x19, #0x10]            // blob address
    ldp w21, w22, [x19, #0x18]       // blob bytes, records
    add x23, x19, #0x20              // blob in the buffer
    add x24, x23, w21, uxtw          // first record
    add x25, x24, x22, lsl #5        // end of the records
    cmp x25, x7
    b.ne free
// --- settings the menu saved last time, else the ones in the file. No file, a damaged one and a look that failed for a moment
//     can give the same error, and the next change in the menu would save the defaults: look three times, 100 ms apart
    mov w26, #-1                     // no saved settings
    mov w27, #3
6:  adr x0, cfg
    add x1, x19, #0x1000
    add x1, x1, #SIZE - 0x1000
    mov w2, #0x20
    CALL CARD_READ
    cmp w0, #16
    b.ne 7f
    add x1, x19, #0x1000
    add x1, x1, #SIZE - 0x1000
    ldp w2, w3, [x1]
    ldr w4, [x1, #8]
    ldr w5, =0x434B3953              // "S9KC"
    cmp w2, w5
    b.ne 7f
    mvn w4, w4
    cmp w3, w4
    b.ne 7f
    tst w3, #0xfefefefe
    b.ne 7f
    lsr w4, w3, #24
    cbnz w4, 7f
    mov w26, w3
    b 1f
7:  subs w27, w27, #1
    b.eq 1f
    mov w0, #100
    CALL DELAY
    b 6b
1:  mov x1, x24
2:  ldr w5, [x1, #0x18]
    tbz w5, #3, 3f
    cmn w26, #1
    b.ne 4f
    ldr w26, [x1, #0x10]
4:  str x26, [x1, #0x10]
3:  tbz w5, #4, 5f
    lsr w4, w5, #5                   // (flags >> 8) * 8, the low bits do not count in a shift by register
    and w4, w4, #0x18
    lsr w4, w26, w4
    tbnz w4, #0, 5f
    ldr x3, [x1, #8]
    str x3, [x1, #0x10]
5:  add x1, x1, #0x20
    cmp x1, x25
    b.lo 2b
// --- look only: the gap is empty and every word is stock. Part of the program is loaded late in the start, so words may
//     need time to appear; then look again a second later, when the camera is surely done with loading them.
    mov w27, #0                      // looks so far
    mov w26, #0                      // good looks in a row
look:
    mov w28, #5
    mov x1, x20
    add x2, x20, w21, uxtw
1:  ldr x3, [x1], #8
    cbnz x3, free                    // already there, or something else is
    cmp x1, x2
    b.lo 1b
    mov w28, #6
    mov x1, x24
1:  ldp x2, x3, [x1]
    ldp x4, x5, [x1, #0x10]
    tbz w5, #2, 2f
    mov x6, x2
    add x7, x2, x3
    bl hash
    cmp w8, w4
    b.ne 3f
    b 5f
2:  ldr x4, [x2]
    cmp x4, x3
    b.ne 3f
5:  add x1, x1, #0x20
    cmp x1, x25
    b.lo 1b
// the camera must not be showing its menu, nor be working on a picture
    ldr x1, =SCREEN
    ldrh w1, [x1]
    mov w2, #0x1002
    cmp w1, w2
    b.eq 3f
    mov w2, #0x1011
    sub w1, w1, w2
    cmp w1, #1
    b.ls 3f
    ldr x1, =TABLE
    ldr x1, [x1]
    ldr x2, =MOVED
    sub x1, x2, x1
    cmp x1, #0
    ccmp x1, #16, #4, ne
    b.eq 3f
    ldr x1, =PICTURES
    add x2, x1, #0x100
1:  ldr x3, [x1], #8
    cbnz x3, 3f
    cmp x1, x2
    b.lo 1b
    add w26, w26, #1
    cmp w26, #2
    b.eq write
    mov w0, #1000
    b 4f
3:  mov w26, #0
    mov w0, #50
4:  add w27, w27, #1
    cmp w27, #TRIES
    b.hi free
    CALL DELAY
    b look
write:
// --- write: blob, sync, then the records in file order
    mov x1, x23
    mov x2, x20
1:  ldr x3, [x1], #8
    str x3, [x2], #8
    cmp x1, x24
    b.lo 1b
    bl sync
    mov x26, x24
1:  ldp x2, x3, [x26]
    ldp x4, x5, [x26, #0x10]
    tbz w5, #1, 2f
    bl sync
    ldp x2, x3, [x26]
    ldp x4, x5, [x26, #0x10]
2:  tbnz w5, #0, 3f
    cmp x3, x4
    b.eq 3f                          // only looked at: never written
    dmb ish                          // other cores must see the records in this order
    str x4, [x2]
3:  add x26, x26, #0x20
    cmp x26, x25
    b.lo 1b
    bl sync
// --- read back
    mov x1, x23
    mov x2, x20
1:  ldr x3, [x1], #8
    ldr x4, [x2], #8
    cmp x3, x4
    b.ne undo
    cmp x1, x24
    b.lo 1b
    mov x1, x24
1:  ldp x2, x3, [x1]
    ldp x4, x5, [x1, #0x10]
    tbnz w5, #0, 2f
    ldr x6, [x2]
    cmp x6, x4
    b.ne undo
2:  add x1, x1, #0x20
    cmp x1, x25
    b.lo 1b
    ldr x1, =ARM                     // one byte: the one before it belongs to the menu
    mov w2, #1
    dmb ish
    strb w2, [x1]
    mov w28, #0
    b free
// --- last record first, the blob at the very end
undo:
    mov w28, #7
    mov x1, x25
1:  sub x1, x1, #0x20
    ldp x2, x3, [x1]
    ldp x4, x5, [x1, #0x10]
    tbnz w5, #0, 2f
    ldr x6, [x2]
    cmp x6, x4
    b.ne 2f
    dmb ish
    str x3, [x2]
2:  cmp x1, x24
    b.hi 1b
    bl sync
    mov x1, x20
    add x2, x20, w21, uxtw
1:  str xzr, [x1], #8
    cmp x1, x2
    b.lo 1b
    ldr x1, =ARM - 1
    str xzr, [x1]                    // no code of ours is left that could set it
    bl sync
free:
    mov x0, x19
    CALL FREE
// ---- the video part
video:
    mov w27, #2
    ldr x1, =SCHED                   // not stock: already loaded, or something else is there
    ldr x1, [x1]
    ldr x2, =0xB0000014A9BB53F3
    cmp x1, x2
    b.ne out
    ldr x1, =LIVE
    ldr x1, [x1]
    ldr x2, =0xF942642890000001
    cmp x1, x2
    b.ne out
    ldr x1, =FRAME                   // here only a branch of ours stops it, the start routine waits for the stock word
    ldr w2, [x1]
    ldr x19, =MEM
    lsr w3, w2, #26
    cmp w3, #5
    b.ne 1f
    sbfiz x2, x2, #2, #26
    add x2, x1, x2
    sub x2, x2, x19
    cmp x2, #VSIZE
    b.lo out
// the memory must be power-up noise, nearly all ones: no word with 16 or more zero bits. Our mark means that all this is left
// over from us after a short power loss.
1:  mov w27, #3
    ldr x20, =MARK
    ldr w21, =0x564B3953             // "S9KV"
    ldr w1, [x20]
    cmp w1, w21
    b.eq 4f
    mov x1, x19
    ldr x2, =MEM_END
    mov x5, #0x0101010101010101
2:  ldr x3, [x1], #8
    mvn x3, x3
    cbz x3, 3f
    lsr x4, x3, #1
    and x4, x4, #0x5555555555555555
    sub x3, x3, x4
    and x4, x3, #0x3333333333333333
    lsr x3, x3, #2
    and x3, x3, #0x3333333333333333
    add x3, x3, x4
    add x3, x3, x3, lsr #4
    and x3, x3, #0x0f0f0f0f0f0f0f0f
    mul x3, x3, x5
    lsr x3, x3, #56
    cmp w3, #16
    b.hs out
3:  cmp x1, x2
    b.lo 2b
    orr x1, x21, #0x100000000        // version 1. From here on the memory is ours
    str x1, [x20]
4:  mov w27, #4
    ldr x19, =VFILE
    adr x0, vname
    mov x1, x19
    mov w2, #VSIZE
    CALL CARD_READ
    cmp w0, #0x20
    b.le out
    ldp w1, w2, [x19]
    ldp w3, w4, [x19, #8]
    cmp w1, w21
    b.ne out
    cmp w4, #0x210
    b.ne out
    add w5, w2, #0x20
    cmp w0, w5
    b.ne out
    add x6, x19, #0x20
    add x7, x6, w2, uxtw
    bl hash
    cmp w8, w3
    b.ne out
    dc cvac, x20
    mov x1, x19
5:  dc cvac, x1
    add x1, x1, #64
    cmp x1, x7
    b.lo 5b
    dsb sy
    ic ialluis
    dsb ish
    isb
    ldr w1, [x19, #0x10]
    add x1, x19, w1, uxtw
    mov x0, x19
    blr x1
    mov w27, w0
out:
    mov w0, w28
    mov w1, w27
    ldp x19, x20, [sp, #0x10]
    ldp x21, x22, [sp, #0x20]
    ldp x23, x24, [sp, #0x30]
    ldp x25, x26, [sp, #0x40]
    ldp x27, x28, [sp, #0x50]
    ldp x29, x30, [sp], #0x60
    ret
// --- FNV-1a of x6..x7 -> w8. Uses x6, x9, x10.
hash:
    ldr w8, =0x811C9DC5
    ldr w9, =0x01000193
1:  ldrb w10, [x6], #1
    eor w8, w8, w10
    mul w8, w8, w9
    cmp x6, x7
    b.lo 1b
    ret
// --- clean every touched line to the point of coherency, then drop the instruction caches of all cores. Uses x9-x13.
sync:
    mov x9, x20
    add x10, x20, w21, uxtw
1:  dc cvac, x9
    add x9, x9, #64
    cmp x9, x10
    b.lo 1b
    sub x10, x10, #1
    dc cvac, x10
    mov x11, x24
2:  ldr x12, [x11], #0x20
    dc cvac, x12
    cmp x11, x25
    b.lo 2b
    dsb sy
    ic ialluis
    dsb ish
    isb
    ret
name: .asciz "A:\\S9KIT.DAT"
cfg: .asciz "A:\\S9KIT.CFG"
vname: .asciz "A:\\S9KVID.DAT"
    .balign 8
    .ltorg
