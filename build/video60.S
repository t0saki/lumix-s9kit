// Copyright (c) 2026 lumix-s9kit contributors
// SPDX-License-Identifier: MIT
// Full-frame 3K 59.94p: keeps the 38 words of video60_words.S in place while, and only while, the camera is on video with MOV
// 4K 59.94p 4:2:0 (quality 0x0B5). RAM only. Included in video.S; can also be assembled alone.
//   hook_copy1, hook_copy2  replace `bl COPY`, the settings copy every change of dial, format or quality goes through
//   hook_restore            replaces `bl MSG` in the task that sets up every frame: second restore point, before the message is
//                           worked on. For a change made during a recording, or without a settings copy. Restores, never applies
//   k60_check               about once a second: last restore, compares the words, reports, frees a lock or a count that a power
//                           cut left behind. Call it from hook_sched
// Nothing in here is ever written to. State is in the control page, which starts as 0, so the first look only learns.
    .equ K60_CTL, 0x11E5C0000        // control page of video.S. x19 points there
    .equ K60_ON, 0x44                // word, C_K60 of video.S: 1 = the tables are in place
    .equ K60_SAVED, 0x34             // word, C_SAVED of video.S: 0 = the status file must be written
    .equ K60_MEM, 0x3C               // word, C_MEM of video.S: 1 = our code or this list was changed in memory: never apply it
    .equ K60_ALIVE, 0xF0             // 8 bytes: time of the last pass of k60_check, or of the first of us after a break
    .equ K60_GAP, 120000000          // 5 s, as GAP in video.S: the camera was off in between
    .equ K60_SETTING, 0x11C339105    // byte, the menu row
    .equ K60_REC, 0x116AEA800        // byte, 1 = a clip is being recorded. Written once per frame from REC_NOW
    .equ K60_PICTURES, 0x116832950   // use counts of still pictures, 256 bytes
    .equ K60_VIDEO, 0x11644B8AE      // bit 0: dial on a video position
    .equ K60_COPY, 0x11C951820       // stock: settings copy (x0, w1)
    .equ K60_MSG, 0x11C85CCE0        // stock: counts the messages of the frame task, no arguments
    .equ K60_QUALITY, 0x11C96D630    // stock: (0) -> id of the recording quality
    .equ K60_LC, 0x11C972D90         // stock: Live Cropping works at present
    .equ K60_REC_NOW, 0x11CB9A800    // stock: the movie state machine is recording
                                     // our 0x30 bytes, up to the mark at the end of the page
    .equ K_PREV, 0xFC0               // bytes: this mode was already selected the last time
    .equ K_WHY, 0xFC1                // 0 in place, 1 setting OFF, 2 photos in process, 3 Live Cropping, 4 a word was not stock,
                                     // 5 a word was changed under us, 6 already selected: turn the dial once, 7 not this mode,
                                     // 8 our code was changed
    .equ K_RESELECT, 0xFC2           // 1 = restored too late: choose the quality again before recording
    .equ K_SEEN, 0xFC3
    .equ K_LOCK, 0xFC4
    .equ K_AGAIN, 0xFC5
    .equ K_COPIES, 0xFC8             // words: settings copies running now
    .equ K_CALLS, 0xFCC              // settings copies
    .equ K_RECSET, 0xFD0             // changes of mode during a recording
    .equ K_APPLIED, 0xFD4            // counts
    .equ K_RESTORED, 0xFD8
    .equ K_LATE, 0xFDC               // of them at the second restore point
    .equ K_KEY, 0xFE0                // choice at a too late restore: quality | video << 16
    .equ K_OLDLOCK, 0xFE4            // bytes: passes of k60_check that found the lock taken since somebody last got it,
    .equ K_OLDCOPY, 0xFE5            // and settings copies running since there was last none
    .equ K_FREED, 0xFE6              // times one of the two was cleared
    .equ K_STUCK, 3                  // passes, i.e. more than 2 s, for a break shorter than K60_GAP. A lock is held for microseconds,
                                     // a copy takes about 1 ms
    .equ K_TOLD, 0xFE8               // 8 bytes: what the last pass of k60_check saw
    .macro K60_CALL f
    ldr x16, =\f
    blr x16
    .endm
    .macro K60_INC off
    ldr w9, [x19, #\off]
    add w9, w9, #1
    str w9, [x19, #\off]
    .endm
    .macro K60_ADD off, n            // on any core, never below 0. Result in w10
    add x9, x19, #\off
9:  ldaxr w10, [x9]
    add w10, w10, \n
    bic w10, w10, w10, asr #31
    stlxr w11, w10, [x9]
    cbnz w11, 9b
    .endm

hook_copy1:
hook_copy2:
    stp x29, x30, [sp, #-0x50]!
    mov x29, sp
    stp x19, x20, [sp, #0x10]
    stp x21, x22, [sp, #0x20]
    stp x23, x24, [sp, #0x30]
    stp x0, x1, [sp, #0x40]
    ldr x19, =K60_CTL
    bl k60_alive
    ldrb w9, [x19, #K_SEEN]
    cbnz w9, 1f
    bl k60_decide                    // first time: what is selected before this change
1:  K60_ADD K_COPIES, #1
    K60_INC K_CALLS
    ldp x0, x1, [sp, #0x40]
    K60_CALL K60_COPY
    stp x0, x1, [sp, #0x40]
    bl k60_decide
    K60_ADD K_COPIES, #-1
    cbnz w10, 1f
    strb wzr, [x19, #K_OLDCOPY]
1:  ldp x0, x1, [sp, #0x40]
    ldp x19, x20, [sp, #0x10]
    ldp x21, x22, [sp, #0x20]
    ldp x23, x24, [sp, #0x30]
    ldp x29, x30, [sp], #0x50
    ret

// ==== second restore point. Returns through the stock function. The lock is never waited for here either ====
hook_restore:
    ldr x9, =K60_CTL
    ldr w9, [x9, #K60_ON]
    cbz w9, 1f                       // nearly always
    stp x29, x30, [sp, #-0x40]!
    mov x29, sp
    stp x19, x20, [sp, #0x10]
    stp x21, x22, [sp, #0x20]
    stp x23, x24, [sp, #0x30]
    ldr x19, =K60_CTL
    bl k60_alive
    mov w24, #0
    bl k60_look
    ldp x19, x20, [sp, #0x10]
    ldp x21, x22, [sp, #0x20]
    ldp x23, x24, [sp, #0x30]
    ldp x29, x30, [sp], #0x40
1:  ldr x16, =K60_MSG
    br x16

// ==== keeps x0-x8 ====
k60_check:
    stp x29, x30, [sp, #-0x90]!
    mov x29, sp
    stp x19, x20, [sp, #0x10]
    stp x21, x22, [sp, #0x20]
    stp x23, x24, [sp, #0x30]
    stp x0, x1, [sp, #0x40]
    stp x2, x3, [sp, #0x50]
    stp x4, x5, [sp, #0x60]
    stp x6, x7, [sp, #0x70]
    str x8, [sp, #0x80]
    ldr x19, =K60_CTL
    bl k60_alive
    mrs x9, cntvct_el0
    str x9, [x19, #K60_ALIVE]
    mov w24, #1
    ldrb w9, [x19, #K_LOCK]
    cbz w9, 2f
    ldrb w10, [x19, #K_OLDLOCK]
    add w10, w10, #1
    strb w10, [x19, #K_OLDLOCK]
    cmp w10, #K_STUCK
    b.lo 2f
    bl k60_unlock                    // k60_look puts right what was cut off; it never applies
    bl k60_freed
2:  ldr w9, [x19, #K_COPIES]
    cbz w9, 4f
    ldrb w10, [x19, #K_OLDCOPY]
    add w10, w10, #1
    strb w10, [x19, #K_OLDCOPY]
    cmp w10, #K_STUCK
    b.lo 4f
    add x11, x19, #K_COPIES
    ldaxr w10, [x11]
    cmp w10, w9
    b.ne 3f                          // a copy began just now: next time
    stlxr w10, wzr, [x11]
    cbnz w10, 4f
    strb wzr, [x19, #K_OLDCOPY]
    bl k60_freed
3:  clrex
4:  bl k60_look
    ldr w9, [x19, #K_PREV]           // with K_WHY, K_RESELECT, K_SEEN
    ldr w10, [x19, #K_RECSET]
    orr x9, x9, x10, lsl #32
    ldr x10, [x19, #K_TOLD]
    cmp x9, x10
    b.eq 1f
    str x9, [x19, #K_TOLD]
    str wzr, [x19, #K60_SAVED]
1:  ldp x19, x20, [sp, #0x10]
    ldp x21, x22, [sp, #0x20]
    ldp x23, x24, [sp, #0x30]
    ldp x0, x1, [sp, #0x40]
    ldp x2, x3, [sp, #0x50]
    ldp x4, x5, [sp, #0x60]
    ldp x6, x7, [sp, #0x70]
    ldr x8, [sp, #0x80]
    ldp x29, x30, [sp], #0x90
    ret
k60_freed:
    ldrb w9, [x19, #K_FREED]
    add w9, w9, #1
    strb w9, [x19, #K_FREED]
    strb wzr, [x19, #K_SEEN]         // K_PREV and K_WHY may be half done: learn again
    str xzr, [x19, #K_TOLD]          // worth a new status file
    ret

// ==== every way in comes through here first: x19 state. After the camera was off (memory kept, more than 5 s) the first of us clears
//      what was held at that moment, and looks at the tables before the first frame is set up. Whoever takes the lock has renewed the
//      time before, so what is found here together with the old time is surely left over. Changes w24
k60_alive:
    str x30, [sp, #-0x10]!
    add x9, x19, #K60_ALIVE
1:  ldar x10, [x9]
    isb                              // not a time from before that load
    mrs x11, cntvct_el0
    sub x12, x11, x10
    ldr x13, =K60_GAP
    cmp x12, x13
    b.ls 4f                          // nearly always
    ldrb w13, [x19, #K_LOCK]
    ldr w14, [x19, #K_COPIES]
    dmb ishld
    ldaxr x12, [x9]
    cmp x12, x10
    b.ne 2f
    stlxr w12, x11, [x9]
    cbnz w12, 1b
    b 3f
2:  clrex                            // somebody else was first
    b 1b
3:  ldr w12, [x19, #K60_ON]
    orr w10, w13, w14
    orr w12, w12, w10
    cbz w12, 4f
    cbz w10, 5f
    neg w12, w14
    K60_ADD K_COPIES, w12
    strb wzr, [x19, #K_OLDCOPY]
    cbz w13, 6f
    strb wzr, [x19, #K_OLDLOCK]
    bl k60_unlock
6:  bl k60_freed
5:  mov w24, #2
    bl k60_look                      // compares all words: some may be half done or loaded again. Never applies
4:  ldr x30, [sp], #0x10
    ret

// ==== after a settings copy: x19 state. The decision is made while holding the lock, never waiting for it ====
k60_decide:
    str x30, [sp, #-0x10]!
d_again:
    bl k60_lock
    cbz w10, 1f
    add x9, x19, #K_AGAIN            // the holder looks at this after letting go
    mov w11, #1
    stlrb w11, [x9]
    dmb ish
    ldrb w10, [x19, #K_LOCK]         // it may have left just before it could see the request
    cbz w10, d_again
    b d_out
1:  bl k60_state
    ldrb w9, [x19, #K_SEEN]
    cbnz w9, 2f
    mov w9, #1
    strb w9, [x19, #K_SEEN]
    strb w20, [x19, #K_PREV]         // whatever is selected now was set up with stock tables
2:  ldrb w9, [x19, #K_RESELECT]
    cbz w9, 3f
    ldr w9, [x19, #K_KEY]
    cmp w9, w21
    b.eq 3f
    strb wzr, [x19, #K_RESELECT]     // something else was chosen after that restore
3:  ldrb w14, [x19, #K_PREV]
    strb w20, [x19, #K_PREV]
    cbnz w23, d_rec
    cbz w20, d_leave
    ldr w9, [x19, #K60_ON]
    mov w22, #0
    cbnz w9, d_why
    mov w22, #8
    ldr w9, [x19, #K60_MEM]
    cbnz w9, d_why                   // the row can be switched ON again, the list may still be the damaged part
    mov w22, #6
    cbnz w14, d_why                  // never apply to a picture that is already running
    mov w22, #1
    ldr x9, =K60_SETTING
    ldrb w9, [x9]
    cbz w9, d_why
    mov w22, #2
    ldr x9, =K60_PICTURES
    add x10, x9, #0x100
    mov x12, #0
5:  ldr x11, [x9], #8
    orr x12, x12, x11
    cmp x9, x10
    b.lo 5b
    cbnz x12, d_why
    bl k60_apply
    cbz w23, d_why
d_rec:                               // recording: no word changes
    cmp w14, w20
    b.eq d_unlock
    K60_INC K_RECSET
    ldr w9, [x19, #K60_ON]
    cbnz w9, d_unlock                // hook_restore looks at it with every frame
    mov w9, #6
    cmp w20, #0
    csel w22, w9, w22, ne
    b d_why
d_leave:
    bl k60_restore                   // only if they are in place
    cbnz w23, d_rec
d_why:
    strb w22, [x19, #K_WHY]
d_unlock:
    bl k60_unlock
    cbnz w10, d_again                // a caller was turned away: decide again with the settings of now
d_out:
    ldr x30, [sp], #0x10
    ret

// ==== the tables against the present settings, w24: 1 = from k60_check, 2 = from k60_alive. The lock is taken only if something must change, so that
//      a settings copy that comes in between can decide at once ====
k60_look:
    str x30, [sp, #-0x10]!
    ldr x19, =K60_CTL
    bl k60_view
    cbz w9, l_end
    bl k60_lock
    cbnz w10, l_end
    bl k60_view                      // again, now that nobody else changes anything
    cbz w9, l_unlock
    ldr w9, [x19, #K60_ON]
    cbnz w9, 1f
    mov w9, #1                       // first look, or changed without a settings copy: too late to apply
    strb w9, [x19, #K_SEEN]
    strb w20, [x19, #K_PREV]
    mov w9, #6
    cmp w20, #0
    csel w22, w9, w22, ne
    strb w22, [x19, #K_WHY]
    b l_unlock
1:  bl k60_restore
    cbnz w23, l_unlock               // a recording has just begun: after it
    strb w20, [x19, #K_PREV]         // 1 after a lost word: only a new choice applies again
    mov w9, #5
    cmp w20, #0
    csel w22, w9, w22, ne
    strb w22, [x19, #K_WHY]
    tbnz w24, #0, 2f
    K60_INC K_LATE
    b l_unlock
2:  mov w9, #1
    strb w9, [x19, #K_RESELECT]
    str w21, [x19, #K_KEY]
l_unlock:
    bl k60_unlock
    cbz w10, l_end
    bl k60_decide                    // a settings copy was turned away meanwhile
l_end:
    ldr x30, [sp], #0x10
    ret
// ---- w9: 1 = something must change; then w20-w23 as from k60_state. Only between settings copies: during one the settings may be
//      half written, and hook_copy decides at its end
k60_view:
    str x30, [sp, #-0x10]!
    ldr w9, [x19, #K_CALLS]
    str w9, [sp, #8]
    dmb ish
    ldr w9, [x19, #K_COPIES]
    cbnz w9, v_no
    bl k60_state
    dmb ish
    ldr w9, [x19, #K_COPIES]
    ldr w10, [x19, #K_CALLS]
    ldr w11, [sp, #8]
    cmp w10, w11
    ccmp w9, #0, #0, eq
    ccmp w23, #0, #0, eq             // recording: no word changes
    b.ne v_no
    ldr w9, [x19, #K60_ON]
    cbnz w9, 1f
    ldrb w9, [x19, #K_SEEN]
    ldrb w10, [x19, #K_PREV]
    cmp w10, w20
    ccmp w9, #0, #4, eq
    b.ne v_no
    b v_yes
1:  cbz w20, v_yes
    cbz w24, v_no
    adr x9, k60_list                 // still all ours?
    adr x10, k60_list_end
2:  ldr x11, [x9]
    ldr x12, [x9, #16]
    add x9, x9, #24
    ldr x13, [x11]
    cmp x13, x12
    b.ne v_yes
    cmp x9, x10
    b.lo 2b
v_no:
    mov w9, #0
    b 3f
v_yes:
    mov w9, #1
3:  ldr x30, [sp], #0x10
    ret

// ---- w20: this mode is selected and allowed, w21: quality | video << 16, w22: reason if not, w23: recording
k60_state:
    str x30, [sp, #-0x10]!
    bl k60_rec
    mov w0, #0
    K60_CALL K60_QUALITY
    and w21, w0, #0xffff
    ldr x9, =K60_VIDEO
    ldrb w9, [x9]
    bfi w21, w9, #16, #1
    K60_CALL K60_LC
    and w0, w0, #0xff
    mov w9, #0xb5
    movk w9, #1, lsl #16
    mov w22, #7
    cmp w21, w9
    cset w20, eq
    b.ne 1f
    cbz w0, 1f
    mov w20, #0
    mov w22, #3
1:  ldr x30, [sp], #0x10
    ret
// ---- w23: 1 = recording. Uses x0-x2, x9, x16
k60_rec:
    str x30, [sp, #-0x10]!
    K60_CALL K60_REC_NOW
    and w23, w0, #0xff
    ldr x9, =K60_REC
    ldrb w9, [x9]
    cmp w9, #1
    csinc w23, w23, wzr, ne
    ldr x30, [sp], #0x10
    ret
// ---- w10: 0 = got it
k60_lock:
    add x9, x19, #K_LOCK
1:  ldaxrb w10, [x9]
    cbnz w10, 2f
    mov w11, #1
    stlxrb w12, w11, [x9]
    cbnz w12, 1b
    strb wzr, [x19, #K_OLDLOCK]
    ret
2:  clrex
    ret
// ---- w10: 1 = somebody was turned away; the request is taken
k60_unlock:
    add x9, x19, #K_LOCK
    stlrb wzr, [x9]
    add x9, x19, #K_AGAIN
1:  ldaxrb w10, [x9]
    cbz w10, 2f
    stlxrb w11, wzr, [x9]
    cbnz w11, 1b
    ret
2:  clrex
    ret
// ---- all words or none. w22 = reason. Both look for a recording once more right before the first word: w23 = 1, nothing written
k60_apply:
    str x30, [sp, #-0x10]!
    adr x9, k60_list
    adr x10, k60_list_end
1:  ldp x11, x12, [x9], #24
    ldr x13, [x11]
    cmp x13, x12
    b.ne 3f
    cmp x9, x10
    b.lo 1b
    bl k60_rec
    cbnz w23, 4f
    add x9, x19, #K60_ON
    mov w11, #1
    str w11, [x9]                    // before the first word, also in memory
    strb wzr, [x19, #K_WHY]
    dc cvac, x9
    dsb sy
    adr x9, k60_list
2:  ldr x11, [x9], #16
    ldr x12, [x9], #8
    dmb ish
    str x12, [x11]
    cmp x9, x10
    b.lo 2b
    bl k60_sync
    K60_INC K_APPLIED
    mov w22, #0
    b 4f
3:  ldr x9, =K60_SETTING
    strb wzr, [x9]
    mov w22, #4
4:  ldr x30, [sp], #0x10
    ret
// ---- last word first; a word that is not ours any more is left alone. Keeps w14
k60_restore:
    str x30, [sp, #-0x10]!
    ldr w9, [x19, #K60_ON]
    cbz w9, 3f
    bl k60_rec
    cbnz w23, 3f
    adr x9, k60_list
    adr x10, k60_list_end
1:  sub x10, x10, #24
    ldp x11, x12, [x10]
    ldr x13, [x10, #16]
    ldr x15, [x11]
    cmp x15, x13
    b.ne 2f
    dmb ish
    str x12, [x11]
2:  cmp x10, x9
    b.hi 1b
    bl k60_sync
    str wzr, [x19, #K60_ON]          // after the last word, also in memory
    K60_INC K_RESTORED
3:  ldr x30, [sp], #0x10
    ret
k60_sync:
    adr x9, k60_list
    adr x10, k60_list_end
1:  ldr x11, [x9], #24
    dc cvac, x11
    cmp x9, x10
    b.lo 1b
    dsb sy
    ic ialluis
    dsb ish
    isb
    ret
    .ltorg
    .balign 8
k60_rows:                            // block rows of 1984 lines in 62 blocks of 32: 8 rows, the last height is implied
    .hword 8, 8, 8, 8, 8, 8, 8, 7
    .space 0x32                      // the stock code reads 0x42 bytes
    .balign 8
k60_list:                            // {address, stock, new}, in writing order
    .include "video60_words.S"
k60_list_end:
