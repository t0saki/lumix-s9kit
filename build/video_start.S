// Copyright (c) 2026 lumix-s9kit contributors
// SPDX-License-Identifier: MIT
// Start routine of S9KVID.DAT. card.S has read the file to 0x11E5B9000, checked it and synced the caches; it calls this
// with x0 = the file. Reads the two saved settings (OFF without the five menu rows), looks at everything, copies the blob to its place, then writes the hooks
// and, last of all, the settings. RAM only.
// Returns 0 = loaded, 5 = a word is not stock, never came, or the camera was recording, 6 = the copy is not right (nothing
// hooked), 7 = hooks written and taken back.
// Behind this code: the 38 words of the 60p mode, {address, stock, new} each, start and end in the blob | address and pair count of ctl_init | hooks {address, old, new}, 0 | words to look at {address, value}, 0.
    .equ MEM, 0x11E5B6000            // blob; up to 0x11E675FFF everything belongs to the logger
    .equ CTL, 0x11E5C0000            // control page
    .equ CTL_KEEP, 0xFF0             // end of the part that is cleared: card.S has put our mark there
    .equ DELAY, 0x11C337B9C          // stock: (milliseconds)
    .equ RECORDING, 0x116AEA800      // byte, 1 = a clip is being recorded
    .equ GYRO, 0x11C339104           // state bytes: + 0 gyro logging on, + 1 3K 60p on, + 2 video part loaded, + 3 always 0
    .equ SAVING, 0x11C339110         // state bytes of the menu: + 1 a setting is not saved yet, + 2 a save job is queued or running
    .equ CARD_READ, 0x11CB246A0      // stock: (name, buffer, max) -> bytes read, negative = error
    .equ ROW5, 0x11EA07450           // the last of the menu items: our row number there = the menu with five rows is in place
    .equ ROW5_ID, 0x305
    .equ TRIES, 200                  // x 50 ms
    .equ CFG_LOOKS, 3                // 100 ms apart
    .equ SAVE_WAIT, 60               // x 50 ms: a save takes about half a second. One that failed leaves its mark for good
    .text
entry:
    stp x29, x30, [sp, #-0x80]!      // + 0x60 S9KIT.CFG
    mov x29, sp
    stp x19, x20, [sp, #0x10]
    stp x21, x22, [sp, #0x20]
    stp x23, x24, [sp, #0x30]
    stp x25, x26, [sp, #0x40]
    str x27, [sp, #0x50]
    mov x19, x0
    ldr x20, =MEM
    ldp w21, w22, [x19, #0x14]       // blob: offset in the file, bytes
    add x21, x19, w21, uxtw          // blob in the file
    add x22, x21, w22, uxtw
    adr x23, list + 32               // hooks
    mov x24, x23
1:  ldr x1, [x24], #24
    cbnz x1, 1b
    sub x24, x24, #16                // words to look at
// --- A:\S9KIT.CFG, 16 bytes: "S9KC", photo settings, the same inverted, gyro, 60p, the same inverted. Only the last four count
//     here, checked as the menu checks them when it saves. No file, a damaged one and a look that failed can give the same error:
//     look again before both are taken as OFF. Read before anything is hooked; until the end it is only kept in w27. While the
//     video part is not loaded the menu does not change these four bytes, so a save that comes later does no harm
//     Both stay OFF if the rows are not in the menu: the owner could neither see nor change them. The file is left as it is
    mov w27, #0x10000                // what goes to GYRO at the end: loaded, both OFF
    ldr x1, =ROW5
    ldrh w1, [x1]
    cmp w1, #ROW5_ID
    b.ne c_done
    mov w25, #SAVE_WAIT
    mov w26, #CFG_LOOKS
c_look:
    ldr x1, =SAVING
    ldr w1, [x1]
    tst w1, #0xffff00                // the menu may be replacing the file right now
    b.eq 1f
    cbz w25, 1f
    sub w25, w25, #1
    mov w0, #50
    ldr x16, =DELAY
    blr x16
    b c_look
1:  adr x0, cfg
    add x1, sp, #0x60
    mov w2, #0x20
    ldr x16, =CARD_READ
    blr x16
    cmp w0, #16
    b.ne 2f
    ldr w1, [sp, #0x60]
    ldr w2, [sp, #0x6c]
    ldr w3, =0x434B3953              // "S9KC"
    cmp w1, w3
    b.ne 2f
    mvn w3, w2, lsr #16
    eor w3, w3, w2
    and w4, w2, #0xfefefefe
    orr w3, w3, w4
    tst w3, #0xffff
    b.ne 2f
    bfxil w27, w2, #0, #16
    b c_done
2:  subs w26, w26, #1
    b.eq c_done
    mov w0, #100
    ldr x16, =DELAY
    blr x16
    b c_look
c_done:
// --- look only. P09, with the frame hook, is loaded late in the start: retry, then look again a second later
    mov w25, #0                      // looks so far
    mov w26, #0                      // good looks in a row
look:
    mov x1, x23
1:  ldr x2, [x1]
    cbz x2, 2f
    ldr x3, [x1, #8]
    add x1, x1, #24
    ldr x4, [x2]
    cmp x3, x4
    b.ne 4f
    b 1b
2:  mov x1, x24
3:  ldr x2, [x1]
    cbz x2, 5f
    ldr x3, [x1, #8]
    add x1, x1, #16
    ldr x4, [x2]
    cmp x3, x4
    b.eq 3b
4:  mov w26, #0
    mov w0, #50
    b 6f
5:  ldp x1, x2, [x23, #-32]          // the 60p tables: only looked at. The switch writes them later, if at all
    add x1, x21, x1
    add x2, x21, x2
7:  cmp x1, x2
    b.hs 8f
    ldp x3, x4, [x1], #24
    ldr x5, [x3]
    cmp x4, x5
    b.eq 7b
    b 4b
8:  ldr x1, =GYRO                    // not ours to overwrite unless empty
    ldr w1, [x1]
    cbnz w1, 4b
    ldr x1, =RECORDING
    ldrb w1, [x1]
    cmp w1, #1
    b.eq 4b
    add w26, w26, #1
    cmp w26, #2
    b.eq copy
    mov w0, #1000
6:  add w25, w25, #1
    cmp w25, #TRIES
    mov w10, #5
    b.hi out
    ldr x16, =DELAY
    blr x16
    b look
// --- nothing refers to this memory yet: a failure up to the first hook needs no undo
copy:
    bl hash                          // up to 10 s have passed since card.S checked the file
    mov w10, #6
    ldr w1, [x19, #8]
    cmp w8, w1
    b.ne out
    mov x1, x21
    mov x2, x20
1:  ldr x3, [x1], #8
    str x3, [x2], #8
    cmp x1, x22
    b.lo 1b
    ldr x1, =CTL
    add x2, x1, #CTL_KEEP
2:  str xzr, [x1], #8
    cmp x1, x2
    b.lo 2b
    bl same
    b.ne bad
    ldr x1, =CTL
3:  ldr x3, [x1], #8
    cbnz x3, bad
    cmp x1, x2
    b.lo 3b
    ldp x1, x2, [x23, #-16]          // ctl_init: {offset, value}, 4 bytes each
    ldr x3, =CTL
    add x2, x1, x2, lsl #3
4:  cmp x1, x2
    b.hs 5f
    ldp w4, w5, [x1], #8
    str w5, [x3, x4]
    ldr w6, [x3, x4]
    cmp w5, w6
    b.eq 4b
bad:
    mov w10, #6
    b out
5:  bl sync                          // the code is complete before anything jumps to it
// --- hooks in list order, one aligned store each
    mov x1, x23
1:  ldr x2, [x1]
    cbz x2, 2f
    ldr x4, [x1, #16]
    dmb ish
    str x4, [x2]
    add x1, x1, #24
    b 1b
2:  bl sync
// --- read back, and only then switch on
    bl same
    b.ne undo
    mov x1, x23
3:  ldr x2, [x1]
    cbz x2, 4f
    ldr x4, [x1, #16]
    add x1, x1, #24
    ldr x5, [x2]
    cmp x4, x5
    b.eq 3b
    b undo
4:  ldr x1, =GYRO                    // both settings and "loaded" in one store: 60p was OFF until here, and a save job that sees
    str w27, [x1]                    // "loaded" also sees the settings. The four bytes before belong to the menu
    ldrb w3, [x1, #2]                // the first two may be changed by the menu or the 60p code from now on
    mov w10, #0
    cbnz w3, out
// --- last hook first, only where our value is; the code stays, another core may still be in it
undo:
    ldr x1, =GYRO
    str wzr, [x1]                    // all three. 60p was never on, so its tables were never written
    sub x1, x24, #8                  // the 0 behind the hooks
1:  cmp x1, x23
    b.ls 2f
    sub x1, x1, #24
    ldp x2, x3, [x1]
    ldr x4, [x1, #16]
    ldr x5, [x2]
    cmp x4, x5
    b.ne 1b
    dmb ish
    str x3, [x2]
    b 1b
2:  bl sync
    mov w10, #7
out:
    mov w0, w10
    ldp x19, x20, [sp, #0x10]
    ldp x21, x22, [sp, #0x20]
    ldp x23, x24, [sp, #0x30]
    ldp x25, x26, [sp, #0x40]
    ldr x27, [sp, #0x50]
    ldp x29, x30, [sp], #0x80
    ret
// --- FNV-1a of the file behind its header -> w8. Uses x6, x7, x9, x10.
hash:
    add x6, x19, #0x20
    ldr w7, [x19, #4]
    add x7, x6, x7
    ldr w8, =0x811C9DC5
    ldr w9, =0x01000193
1:  ldrb w10, [x6], #1
    eor w8, w8, w10
    mul w8, w8, w9
    cmp x6, x7
    b.lo 1b
    ret
// --- flags eq if the copy equals the blob in the file. Uses x3-x6.
same:
    mov x5, x21
    mov x6, x20
1:  ldr x3, [x5], #8
    ldr x4, [x6], #8
    cmp x3, x4
    b.ne 2f
    cmp x5, x22
    b.lo 1b
    cmp x3, x4
2:  ret
// --- clean blob, control page, state bytes and hooks to the point of coherency, then drop the instruction caches of all
//     cores. Uses x9, x11-x13.
sync:
    mov x9, x20
    sub x11, x22, x21
    add x11, x9, x11
1:  dc cvac, x9
    add x9, x9, #64
    cmp x9, x11
    b.lo 1b
    ldr x9, =CTL
    add x11, x9, #0x1000
2:  dc cvac, x9
    add x9, x9, #64
    cmp x9, x11
    b.lo 2b
    ldr x9, =GYRO
    dc cvac, x9
    mov x11, x23
3:  ldr x12, [x11], #24
    cbz x12, 4f
    dc cvac, x12
    b 3b
4:  dsb sy
    ic ialluis
    dsb ish
    isb
    ret
cfg: .asciz "A:\\S9KIT.CFG"
    .balign 8
    .ltorg
    .balign 8
list:
