// Copyright (c) 2026 lumix-s9kit contributors
// Copyright (c) 2026 wlxz-v and contributors (logger: sampling, clip naming, queue and JSONL arithmetic, from
//   lumix-s9-mod/experimental_gyro_untested/gyro_logger.py)
// SPDX-License-Identifier: MIT
// Gyro + IBIS logger, writes DCIM\nnn_PANA\Pnnnnnnn.JSONL for Gyroflow beside each clip. RAM only. video_blob.py assembles it,
// video_start.S puts it to 0x11E5B6000 and hooks it in. Nothing in here is ever written to: all state is in the control page.
//   hook_sched, about once a second: names clips, starts the writer job, compares the checksum of this code
//   hook_live, 500 times a second: samples from the start of a recording to its end, watches the clip number
//   hook_frame, once per recorded frame: first and last frame signal of the clip and their number
// A clip that fails one of the checks gets no JSONL; A:\S9KVID.TXT says why.
// The firmware creates only 8.3 names on FAT32 cards (up to 32 GB), so there every clip ends as a card error.
// Builds: RAW also writes .GCSV and .IBS (measurements). CHECK only watches the logger's memory and has only hook_sched.
    .equ BLOB, 0x11E5B6000
    .equ TEXT, 0x11E5B9000           // text buffer, 0x7000 bytes; before that the file from the card
    .equ CTL, 0x11E5C0000            // control page
    .equ RING, 0x11E5C1000           // gyro samples, 3 x 16 bit at 500 Hz, then IBIS records, 4 x 16 bit
    .equ RING_END, 0x11E676000
    .equ DECIM, 2                    // IBIS at 250 Hz
    .ifndef CAP
    .equ CAP, (RING_END - RING - 64) / 10          // gyro samples: 148 s
    .endif
    .equ ICAP, CAP / DECIM + 1
    .equ IRING, (RING + CAP * 6 + 7) & ~7
// firmware
    .equ SCHED_ON, 0x11CAABE34       // where the hooked functions go on
    .equ LIVE_SITE, 0x11C43D3F0
    .equ FRAME_ON, 0x11EE2AEF4
    .equ POST_JOB, 0x11CBE9810       // stock: (function, argument, callback or 0, pointer to 0) -> 0 = queued for a worker task
    .equ WRITE_FILE, 0x11CB245C0     // stock: (name, buffer, bytes) -> bytes written; creates or replaces the file
    .equ READ_FILE, 0x11CB246A0      // stock: (name, buffer, max) -> bytes read, negative = error
    .equ OPEN, 0x11CB23F70           // stock: (handle of 0x28 bytes, name, 3 = the file must exist, 1 = write) -> negative = error
    .equ SEEK, 0x11CB23CB0           // stock: (handle, 0, 2 = from the end) -> position
    .equ WRITE, 0x11CB23C50          // stock: (handle, buffer, bytes) -> bytes written
    .equ CLOSE, 0x11CB23F30
    .equ SPRINTF, 0x11C337314
    .equ QUALITY, 0x11C96D630        // stock: (0) -> id of the recording quality; uses only x0-x2
    .equ RECORDING, 0x116AEA800      // byte, 1 = a clip is being recorded
    .equ PICTURES, 0x116832950       // use counts of still pictures, 256 bytes
    .equ CLIPNUM, 0x10F825A62        // folder and file number, 16 bit each. Only read
    .equ DRIVE, 0x10FA4C333          // card letter
    .equ BIS_PTR, 0x116347640        // must point to BIS
    .equ BIS, 0x1E009300             // stabiliser: + 0x428 gyro, + 0x2FC position, + 0x4FC scale
    .equ SETTINGS, 0x116528000       // five settings that move or crop the picture, see l_capture
    .equ GYRO, 0x11C339104           // state bytes of s9kit: + 0 logging on, + 1 3K 60p on, + 2 video part loaded
// timing, 24 MHz
    .equ TICKS, 48000                // per sample
    .equ FIRST_MIN, 4800000          // first frame signal: 0.2 to 1.5 s after the first sample
    .equ FIRST_MAX, 36000000
    .equ LONGEST, 4 * TICKS          // 8 ms: longest gap between two samples, and most they may be off in all
    .equ GAP, 120000000              // 5 s between two passes: the camera was switched off in between
    .equ SETTLE, 2                   // quiet passes before writing starts or goes on after an interruption
    .equ NAME_WAIT, 10               // passes until a clip number that does not come is guessed
    .equ BUSY_MAX, 30                // passes a job may take without writing a piece
    .equ NO_CARD, -8                 // C_SETTLE when the card could not be used: 10 quiet passes until the next look
    .equ TRIES, 10                   // for one clip
    .equ MOV_TRIES, 3
    .equ STATUS_TRIES, 6
    .ifndef PIECES
    .equ PIECES, 32                  // of PIECE bytes per job: other jobs of the worker task get their turn
    .endif
    .ifndef PIECE
    .equ PIECE, 0x6000               // a JSONL frame needs less than the 0x1000 bytes behind it
    .endif
// control page
    .equ C_BUSY, 0x00
    .equ C_CLIPS, 0x04               // files written
    .equ C_LOST, 0x08                // clips refused
    .equ C_G_W, 0x10                 // samples stored and freed, counting up for ever
    .equ C_G_R, 0x14
    .equ C_I_W, 0x1C
    .equ C_I_R, 0x20
    .equ C_AGE, 0x24                 // passes since the job was posted
    .equ C_PHASE, 0x28               // samples until the next IBIS record
    .equ C_CARD, 0x2C                // 1 = look whether this is still the same card
    .equ C_RESTART, 0x30             // 1 = do not trust the file that is being written
    .equ C_SAVED, 0x34               // 1 = the status file is up to date
    .equ C_STAT_TRY, 0x38
    .equ C_MEM, 0x3C                 // 1 = this code or its data was changed
    .equ C_PIECES, 0x40
    .equ C_K60, 0x44                 // 1 = the 3K 60p tables are in place, see video60.S
    .equ C_LAST_DRIFT, 0x48          // us
    .equ C_HEAD, 0x4C                // clips started and finished, counting up
    .equ C_TAIL, 0x50
    .equ C_CALLS, 0x54
    .equ C_IMU, 0x58
    .equ C_MAX_DT, 0x5C
    .equ C_T_PREV, 0x60
    .equ C_PREV, 0x68                // recording at the previous sample: 0 not known, 1 no, 2 yes
    .equ C_CUR, 0x6C                 // 1 = a clip is being logged
    .equ C_SHOWN, 0x70               // the state bytes at GYRO at the last pass
    .equ C_CLAMPED, 0x74
    .equ C_SETTLE, 0x78
    .equ C_FAILS, 0x7C
    .equ C_ABORTS, 0x80
    .equ C_POST_RET, 0x84
    .equ C_LAST_ERR, 0x88
    .equ C_RUNS, 0x8C
    .equ C_ZERO, 0x90
    .equ C_NOMOV, 0x94
    .equ C_SKIPPED, 0x98             // recordings that were not logged
    .equ C_LAST, 0x9C                // last clip that is done: number, result, frames, longest gap, time
    .equ C_RESULT, 0xA0
    .equ C_LAST_FRAMES, 0xA4
    .equ C_LAST_GAP, 0xA8
    .equ C_NUM, 0xAC                 // clip number now
    .equ C_LAST_FLAGS, 0xB0
    .equ C_VALID, 0xB4
    .equ C_TMP_T, 0xB8
    .equ C_TMP_K, 0xC0
    .equ C_TMP_F, 0xC4
    .equ C_TMP_REC, 0xC8
    .equ C_LAG, 0xD0                 // first sample -> centre of frame 1, ticks
    .equ C_LAST_MS, 0xD4
    .equ C_FRAMES, 0xD8
    .equ C_LAST_CLAMPED, 0xDC
    .equ C_T_PASS, 0xE0
    .equ C_POS, 0xE8                 // of the file being written: bytes | next item << 32 | file << 56, always stored as one
                                     // 0xF0: K60_ALIVE of video60.S
    .equ C_PATH, 0x100
    .equ C_CROP, 0x140
    .equ C_END, 0x500                // per clip, 16 bytes: end of the recording, longest gap between samples, values out of range
    .equ C_QUEUE, 0x600              // per clip, 64 bytes
    .equ C_EXTRA, 0x880              // per clip, 16 bytes: last frame signal, their number, quality id, C_K60
    .equ C_STATUS, 0x900             // text of the status file as it is on the card; ends below 0xFC0, in the check build below 0xB00
    .equ STATUS_MAX, 0x400           // of it, with its 0: same_card compares no more
// clip in the queue. State: 1 recording, 2 ended, 3 has its number
    .equ D_EDGE_OK, 0x04
    .equ D_G_START, 0x08
    .equ D_N, 0x0C
    .equ D_T_FIRST, 0x10
    .equ D_T_LAST, 0x18
    .equ D_I_START, 0x20
    .equ D_I_N, 0x24
    .equ D_PREV, 0x28                // clip numbers: folder | file << 16
    .equ D_NUM, 0x2C
    .equ D_FLAGS, 0x30
    .equ D_WAIT, 0x34
    .equ D_FRAME, 0x38               // first frame signal
    .equ F_TRUNC, 0                  // bit numbers. Memory full: the clip is cut there
    .equ F_GUESSED, 1
    .equ F_IBIS_TRUNC, 2
    .equ F_BAD, 3                    // a sample without stabiliser data
    .equ F_SPLIT, 4                  // the clip number changed during the clip
    .equ F_CARD, 6                   // the card was changed while the clip waited
    .equ F_ESTIMATED, 7              // written with calculated timing
    .equ F_MOVED, 5                  // a setting was on that moves or crops the picture
// profile
    .equ P_ID, 0
    .equ P_FLAGS, 2
    .equ P_GUESS, 3                  // 1: the timing is calculated, not measured
    .equ P_TICKS, 4                  // per frame
    .equ P_NUM, 8                    // frames per second = NUM / DEN
    .equ P_DEN, 12
    .equ P_READOUT, 16               // us
    .equ P_LATE, 20                  // us: Gyroflow (Omni) wants the position logged this much after a row's time
    .equ P_LEAD, 24                  // ticks: centre of frame 1 -> first frame signal
    .equ P_SIZE, 28                  // width, height, crop x, y, width, height, 16 bit each
    .equ P_RATE, 40                  // texts
    .equ P_RO, 64
    .equ P_BYTES, 72
    .equ NEEDS_60P, 0                // bit numbers in P_FLAGS
    .equ GETS_JSONL, 1

    .macro CALL f
    ldr x16, =\f
    blr x16
    .endm
    .macro INC off, tmp=w14, base=x9
    ldr \tmp, [\base, #\off]
    add \tmp, \tmp, #1
    str \tmp, [\base, #\off]
    .endm
    .macro FLAG bit                  // set it in the clip x12. Uses w14
    ldr w14, [x12, #D_FLAGS]
    orr w14, w14, #1 << \bit
    str w14, [x12, #D_FLAGS]
    .endm
    .macro SLOT to, n, table, shift, base=x9       // address of entry n & 7 of a table; changes register n
    and w\n, w\n, #7
    add x\to, \base, #\table
    add x\to, x\to, x\n, lsl #\shift
    .endm
    .macro SAT reg, shift            // >> shift, limited to 16 bits. Uses w11
    asr \reg, \reg, #\shift
    sxth w11, \reg
    cmp w11, \reg
    b.eq 9f
    asr \reg, \reg, #31
    eor \reg, \reg, #0x7fff
    INC C_CLAMPED, w11
9:
    .endm
    .macro PRINT format              // append to the text in x24, w25
    add x0, x24, w25, uxtw
    adr x1, \format
    CALL SPRINTF
    add w25, w25, w0
    .endm
    .text
// ==== about once a second. Uses x9-x17; x0-x8 and x30 are kept, the stock function reads no other register at its start ====
start:
hook_sched:
    stp x19, x20, [sp, #-0x50]!      // displaced instruction
    ldr x9, =CTL
    ldr x10, =GYRO + 2
    ldrb w10, [x10]
    cmp w10, #1                      // the start routine is not done yet
    b.ne s_out
    INC C_IMU
    mrs x13, cntvct_el0
    ldr x14, [x9, #C_T_PASS]
    str x13, [x9, #C_T_PASS]
    cbz x14, 1f
    sub x14, x13, x14
    ldr x15, =GAP
    cmp x14, x15
    b.ls 1f
    mov w14, #1                      // switched off in between: a job may have been cut anywhere
    str w14, [x9, #C_RESTART]
    str wzr, [x9, #C_SETTLE]
    ldr w10, [x9, #C_TAIL]
    ldr w11, [x9, #C_HEAD]
    cmp w10, w11
    cset w14, ne
    str w14, [x9, #C_CARD]           // clips wait: they belong to the card that was in the camera
    b.ne 1f
    str wzr, [x9, #C_SAVED]          // none: a new status file, whatever card this is
1:  ldr w10, [x9, #C_MEM]            // is this code still what was loaded?
    cbnz w10, 3f
    ldr x10, =BLOB
    adr x11, sum
    ldr x12, =0xCBF29CE484222325
    ldr x15, =0x100000001B3
2:  ldr x14, [x10], #8
    eor x12, x12, x14
    mul x12, x12, x15
    cmp x10, x11
    b.lo 2b
    ldr x14, [x11]
    cmp x12, x14
    b.eq 3f
    mov w14, #1
    str w14, [x9, #C_MEM]
    str wzr, [x9, #C_SAVED]
    ldr x10, =GYRO
    strb wzr, [x10, #1]              // 60p OFF. From now on video60.S applies nothing, whatever the row says; what is in place is
                                     // still taken back
3:  str x30, [sp, #-0x10]!
    bl k60_check                     // keeps x0-x8
    ldr x30, [sp], #0x10
    ldr x9, =CTL
    ldr x10, =GYRO                   // a row of the menu was changed: the status file shows both
    ldr w10, [x10]
    ldr w14, [x9, #C_SHOWN]
    cmp w10, w14
    b.eq 4f
    str w10, [x9, #C_SHOWN]
    str wzr, [x9, #C_SAVED]
4:
    .ifdef CHECK
// ---- compare 32 pages of the logger's memory with the last round. No writes there; the lines are dropped from the caches
//      first, so that changes by other hardware are seen as well
    .equ C_PAGE, 0x100
    .equ C_ROUNDS, 0x104
    .equ C_CHANGED, 0x108            // pages found changed, first one, passes during a recording
    .equ C_FIRST, 0x10C
    .equ C_RECS, 0x110
    .equ C_SUMS, 0x200               // 8 bytes per page
    .equ NPAGES, (RING_END - BLOB) >> 12
    ldr x10, =RECORDING
    ldrb w10, [x10]
    cmp w10, #1
    b.ne 1f
    INC C_RECS
1:  mov w16, #32
    ldr w10, [x9, #C_PAGE]
k_page:
    ldr x11, =BLOB
    add x11, x11, x10, lsl #12
    add x12, x11, #0x1000
    ldr x13, =0xCBF29CE484222325
    ldr x15, =0x100000001B3
    cmp x11, x9
    b.ne 4f
    add x11, x9, #0x800              // of the control page what this build does not use: 0x800-0x8FF, then 0xB00-0xFBF
    add x12, x9, #0x900
4:  adr x14, blob_end
    cmp x11, x14
    csel x11, x11, x14, hs           // not the code itself
    cmp x11, x12
    b.hs k_next
k_range:
    and x14, x11, #~63
1:  dc civac, x14
    add x14, x14, #64
    cmp x14, x12
    b.lo 1b
    dsb sy
2:  ldr x14, [x11], #8
    eor x13, x13, x14
    mul x13, x13, x15
    cmp x11, x12
    b.lo 2b
    add x14, x9, #0x900
    cmp x12, x14
    b.ne 5f
    add x11, x9, #0xB00
    add x12, x9, #0xFC0
    b k_range
5:  add x14, x9, #C_SUMS
    ldr x15, [x14, x10, lsl #3]
    str x13, [x14, x10, lsl #3]
    ldr w17, [x9, #C_ROUNDS]
    cbz w17, k_next                  // the first round only learns
    cmp x13, x15
    b.eq k_next
    INC C_CHANGED
    str wzr, [x9, #C_SAVED]
    cmp w14, #1
    b.ne k_next
    sub x12, x12, #1
    and x12, x12, #~0xFFF
    str w12, [x9, #C_FIRST]
k_next:
    add w10, w10, #1
    cmp w10, #NPAGES
    b.lo 3f
    mov w10, #0
    INC C_ROUNDS
    mov w15, #10
    udiv w17, w14, w15
    msub w17, w17, w15, w14
    cmp w14, #2                      // report the first comparison and then every tenth round, about once a minute
    ccmp w17, #0, #4, ne
    b.ne 3f
    str wzr, [x9, #C_SAVED]
3:  subs w16, w16, #1
    b.ne k_page
    str w10, [x9, #C_PAGE]
    .endif
// ---- a job still at work?
    ldr w10, [x9, #C_BUSY]
    cbz w10, 4f
    INC C_AGE
    cmp w14, #BUSY_MAX
    b.lo s_out
    str wzr, [x9, #C_BUSY]           // it was cut off by the power switch
    mov w14, #1
    str w14, [x9, #C_RESTART]
4:  ldr x10, =RECORDING
    ldrb w17, [x10]
    cmp w17, #1
    cset w17, eq
    ldr x10, =PICTURES
    add x11, x10, #0x100
5:  ldr x14, [x10], #8
    orr x17, x17, x14
    cmp x10, x11
    b.lo 5b                          // x17 0: nothing is recording, no still picture is being processed
    .ifndef CHECK
    ldr w10, [x9, #C_TAIL]
    ldr w11, [x9, #C_HEAD]
    cmp w10, w11
    b.eq s_wait
    dmb ishld                        // C_HEAD first: the state of a new clip is set before it
    add w14, w10, #1
    SLOT 12, 10, C_QUEUE, 6          // oldest clip
    ldr w13, [x12]
    cbnz w13, 6f
    str w14, [x9, #C_TAIL]           // done, but cut off just before this step. Not INC: the job may still do it as well
    b s_wait
6:  cmp w13, #2
    b.lo s_wait
    b.hi 7f
    INC D_WAIT, w14, x12             // ended, but the camera has not advanced the clip number yet
    cmp w14, #NAME_WAIT
    b.lo s_wait
    ldr w14, [x12, #D_PREV]
    add w14, w14, #1, lsl #12        // guess: previous file number + 1
    add w14, w14, #15, lsl #12
    str w14, [x12, #D_NUM]
    FLAG F_GUESSED
    mov w14, #3
    dmb ish
    str w14, [x12]
    b s_wait
7:  cbnz x17, s_wait                 // the clip waits in memory
    ldr w10, [x9, #C_MEM]
    cbnz w10, s_wait
    ldr w14, [x9, #C_SETTLE]
    cmp w14, #SETTLE
    b.ge s_post                      // set back only by an interruption: between two portions there is no waiting
    add w14, w14, #1
    str w14, [x9, #C_SETTLE]
    cmp w14, #SETTLE
    b.ge s_post
    b s_status
s_wait:
    str wzr, [x9, #C_SETTLE]
s_status:
    .endif
    cbnz x17, s_out
    ldr w10, [x9, #C_SAVED]
    cbnz w10, s_out
s_post:
    mov w14, #1
    str w14, [x9, #C_BUSY]
    str wzr, [x9, #C_AGE]
    dmb ish
    sub sp, sp, #0x50
    stp x0, x1, [sp]
    stp x2, x3, [sp, #0x10]
    stp x4, x5, [sp, #0x20]
    stp x6, x7, [sp, #0x30]
    stp x8, x30, [sp, #0x40]
    adr x0, writer
    mov x1, #0
    mov x2, #0
    add x3, x9, #C_ZERO
    CALL POST_JOB
    ldr x9, =CTL
    str w0, [x9, #C_POST_RET]
    cbz w0, 1f
    str wzr, [x9, #C_BUSY]           // the list is full: try again at the next pass
1:  ldp x0, x1, [sp]
    ldp x2, x3, [sp, #0x10]
    ldp x4, x5, [sp, #0x20]
    ldp x6, x7, [sp, #0x30]
    ldp x8, x30, [sp, #0x40]
    add sp, sp, #0x50
s_out:
    b start + SCHED_ON - BLOB

// ==== job in a stock worker task: a portion of the oldest clip's file, then the status file ====
// x19 control page, x20 clip, x21 its profile, w22 next frame, w23 result, x24/w25 text and its length
writer:
    stp x29, x30, [sp, #-0x70]!      // + 0x60 C_TAIL of the clip
    mov x29, sp
    stp x19, x20, [sp, #0x10]
    stp x21, x22, [sp, #0x20]
    stp x23, x24, [sp, #0x30]
    stp x25, x26, [sp, #0x40]
    stp x27, x28, [sp, #0x50]
    dmb ish
    ldr x19, =CTL
    INC C_RUNS, w0, x19
    .ifndef CHECK
    ldr x24, =TEXT
    mov w25, #0
    str wzr, [x19, #C_PIECES]
    ldr w0, [x19, #C_MEM]
    cbnz w0, w_status
// ---- switched off, or no card for a while: is it the same card? Before anything is written, the status file is the proof
    ldr w0, [x19, #C_CARD]
    cbz w0, 3f
    ldr w0, [x19, #C_TAIL]
    ldr w1, [x19, #C_HEAD]
    cmp w0, w1
    b.eq 2f
    ldr w0, [x19, #C_SETTLE]
    cmp w0, #SETTLE
    b.lt w_exit
    bl busy
    cbnz x0, w_exit
    bl same_card
    cbz w0, 2f
    cmp w0, #2
    b.ne w_no_card
    ldr w10, [x19, #C_TAIL]          // another one: nothing that waits belongs to it
    ldr w11, [x19, #C_HEAD]
1:  sub w13, w11, w10
    sub w13, w13, #1
    cmp w13, #8
    b.hs 2f
    mov w13, w10
    SLOT 12, 13, C_QUEUE, 6, x19
    FLAG F_CARD
    add w10, w10, #1
    b 1b
2:  str wzr, [x19, #C_CARD]
3:  ldr w0, [x19, #C_SETTLE]
    cmp w0, #SETTLE
    b.lt w_status
    ldr w0, [x19, #C_TAIL]
    ldr w1, [x19, #C_HEAD]
    cmp w0, w1
    b.eq w_status
    str w0, [x29, #0x60]
    SLOT 20, 0, C_QUEUE, 6, x19
    add x28, x19, #C_EXTRA
    add x28, x28, x0, lsl #4         // what the frame hook noted
    ldr w0, [x20]
    cmp w0, #3
    b.ne w_status
    dmb ishld
    bl busy
    cbnz x0, w_pause
    mov w22, #0
    mov w23, #12
    ldr w0, [x20, #D_FLAGS]
    tbnz w0, #F_CARD, w_finish
    ldr w0, [x19, #C_RESTART]
    str wzr, [x19, #C_RESTART]
    ldr x1, [x19, #C_POS]
    cmp w0, #0
    ccmp x1, #0, #4, ne
    b.ne w_failed                    // a file was begun: once more from its beginning
// ---- the checks. w23 = result if the next one fails
    ldrh w0, [x28, #12]
    ldrb w1, [x28, #14]
    adr x21, profiles
    mov w23, #1
1:  ldrh w2, [x21, #P_ID]
    cbz w2, w_checked
    cmp w2, w0
    b.eq 2f
    add x21, x21, #P_BYTES
    b 1b
2:  ldrb w2, [x21, #P_FLAGS]
    tbz w2, #NEEDS_60P, 3f
    cbz w1, w_checked                // stock tables: a cropped picture
3:  ldr w2, [x20, #D_FLAGS]
    mov w23, #9
    tbnz w2, #F_SPLIT, w_checked
    mov w23, #10
    tbnz w2, #F_MOVED, w_checked
    mov w23, #5
    tbnz w2, #F_BAD, w_checked
    mov w23, #3
    ldr w0, [x20, #D_EDGE_OK]
    cbz w0, w_checked
    ldr x4, [x20, #D_FRAME]
    cbz x4, w_checked
    ldr x5, [x20, #D_T_FIRST]
    sub x0, x4, x5
    ldr x1, =FIRST_MAX
    cmp x0, x1
    b.hi w_checked
    ldr w1, [x21, #P_LEAD]
    sub w0, w0, w1
    str w0, [x19, #C_LAG]
    bl frame_fits                    // not even one whole frame
    cbz w0, w_checked
    ldr w1, [x28, #8]
    cmp w1, #2
    b.lo w_checked
    mov w23, #6                      // samples: no long gap, and first to last against their number, 0.1 % and 2 samples
    sub x0, x28, #C_EXTRA - C_END    // allowed, but never more than LONGEST: the file times them by their number alone
    ldr w0, [x0, #8]
    ldr w3, =LONGEST
    cmp w0, w3
    b.hi w_checked
    ldr x0, [x20, #D_T_LAST]
    ldr x1, [x20, #D_T_FIRST]
    sub x0, x0, x1
    ldr w1, [x20, #D_N]
    sub w1, w1, #1
    mov w2, #TICKS & 0xffff
    umull x2, w1, w2
    subs x0, x0, x2
    cneg x0, x0, mi
    mov w2, #TICKS / 1000
    umull x2, w1, w2
    add x2, x2, #(2 * TICKS) >> 12, lsl #12
    add x2, x2, #(2 * TICKS) & 0xfff
    cmp x2, x3
    csel x2, x2, x3, lo
    cmp x0, x2
    b.hi w_checked
    mov w23, #4                      // frame signals: the same against the profile, 0.5 % allowed and never more than half a
    ldr w1, [x28, #8]
    sub w1, w1, #1
    ldr w2, [x21, #P_TICKS]
    umull x2, w1, w2
    ldr x0, [x28]
    ldr x1, [x20, #D_FRAME]
    sub x0, x0, x1
    subs x0, x0, x2
    cneg x0, x0, mi                  // frame, or an early signal of another recording passes for frame 1 in a long clip
    ldr w1, [x21, #P_TICKS]
    cmp x1, x0, lsl #1
    b.lo w_checked
    mov w1, #200
    mul x0, x0, x1
    cmp x0, x2
    b.hi w_checked
    mov w23, #2
    ldrb w0, [x21, #P_FLAGS]
    tbz w0, #GETS_JSONL, w_checked
    mov w23, #0
w_checked:
    .ifdef RAW
    cmp w23, #2                      // the measurements are made with these files
    b.eq 1f
    .endif
    cbnz w23, w_finish
1:  ldr x0, [x19, #C_POS]
    cbnz x0, w_go
// ---- before a new file: is there a MOV with that number at all?
    adr x1, f_mov
    bl path
    add x0, x19, #C_PATH
    mov x1, x24
    mov w2, #16
    CALL READ_FILE
    cmp w0, #16
    b.eq w_go
    str w0, [x19, #C_LAST_ERR]
    bl busy
    cbnz x0, w_pause                 // the camera refuses files while it closes a clip
    str wzr, [x19, #C_SETTLE]
    adr x0, f_status                 // no such file, or no card? This one must be there
    mov x1, x24
    mov w2, #16
    CALL READ_FILE
    tbnz w0, #31, w_no_card
    INC C_NOMOV, w0, x19
    cmp w0, #MOV_TRIES
    b.lo w_status
    mov w23, #7
    b w_finish
w_go:
    .ifdef RAW
    ldrb w0, [x19, #C_POS + 7]       // file: 0 GCSV, 1 IBS, 2 JSONL
    cmp w0, #1
    b.eq r_ibs
    b.hi r_jsonl
// ---- GCSV. w22 line, w27 sample of line 0
    adr x1, f_gcsv
    bl path
    ldr w0, [x19, #C_LAG]
    mov w1, #TICKS & 0xffff
    add w0, w0, w1, lsr #1
    udiv w27, w0, w1
    bl item
    ldr w0, [x19, #C_POS]
    cbnz w0, 1f
    add x2, x21, #P_RO
    PRINT t_gcsv
1:  add w0, w22, w27
    ldr w1, [x20, #D_N]
    cmp w0, w1
    b.hs 2f
    bl gyro_ptr
    mov w2, #2000
    mul w2, w22, w2
    ldrsh w3, [x0]
    ldrsh w4, [x0, #2]
    ldrsh w5, [x0, #4]
    PRINT t_line
    add w22, w22, #1
    bl full
    cbz w0, 1b
    b w_stopped
2:  bl last
    cbnz w0, w_stopped
    mov w1, #1
    bl next_file
// ---- IBS: 128 byte header, then the records as they are in memory
r_ibs:
    adr x1, f_ibs
    bl path
    bl item
    ldr w0, [x19, #C_POS]
    cbnz w0, 1f
    bl ibs_head
1:  ldr w0, [x20, #D_I_N]
    cmp w22, w0
    b.hs 2f
    mov w0, w22
    bl ibis_ptr
    ldr x1, [x0]
    str x1, [x24, w25, uxtw]
    add w25, w25, #8
    add w22, w22, #1
    bl full
    cbz w0, 1b
    b w_stopped
2:  bl last
    cbnz w0, w_stopped
    mov w1, #2
    bl next_file
r_jsonl:
    cbnz w23, w_finish               // this mode is still being measured
    .endif
// ---- JSONL. w22 frame, w26 its first row, w27 that of the next one (us, 0 = centre of frame 1), w28 first sample -> 0
    adr x1, f_jsonl
    bl path
    bl item
    ldrh w2, [x21, #P_SIZE + 4]
    ldrh w3, [x21, #P_SIZE + 6]
    ldrh w4, [x21, #P_SIZE + 8]
    ldrh w5, [x21, #P_SIZE + 10]
    add x0, x19, #C_CROP
    adr x1, t_crop
    CALL SPRINTF
j_frame:
    bl frame_fits
    cbz w0, j_end
    cbnz w22, 1f
    ldrh w2, [x21, #P_SIZE]
    ldrh w3, [x21, #P_SIZE + 2]
    add x4, x21, #P_RATE
    mov x5, x4
    mov x6, x4
    ldr w7, [x21, #P_READOUT]
    PRINT t_head
    b 2f
1:  PRINT t_pre
2:  mov w2, w26
    ldr w3, [x21, #P_READOUT]
    add w3, w3, w2
    add w4, w22, #1
    add x5, x19, #C_CROP
    PRINT t_frame
    bl lag_us
    mov w28, w0
    add w1, w26, w28                 // first sample at or after the frame's start
    mov w2, #2000
    add w1, w1, #1999
    udiv w23, w1, w2
j_imu:
    mov w2, #2000
    mul w2, w23, w2
    sub w2, w2, w28
    cmp w2, w27
    b.ge 3f
    str w2, [x19, #C_TMP_T]
    mov w0, w23
    bl gyro_ptr
    ldr w2, [x19, #C_TMP_T]
    ldrsh w3, [x0]
    ldrsh w4, [x0, #2]
    ldrsh w5, [x0, #4]
    lsl w3, w3, #12
    lsl w4, w4, #12
    lsl w5, w5, #12
    PRINT t_imu
    add w23, w23, #1
    b j_imu
3:  sub w25, w25, #1                 // drop the last comma
    PRINT t_mid
    mov w23, #0
j_ibis:
    sub w2, w27, w26
    mul w2, w2, w23
    lsr w2, w2, #3
    add w2, w2, w26                  // evenly spaced: Gyroflow assumes one spacing for the whole clip
    str w2, [x19, #C_TMP_T]
    ldr w0, [x21, #P_LATE]
    add w0, w0, w2
    add w0, w0, w28
    mov w1, #2000 * DECIM
    udiv w3, w0, w1
    msub w15, w3, w1, w0             // interpolate between records w3 and w3 + 1
    stp w3, w15, [x19, #C_TMP_K]
    add w0, w3, #1
    bl ibis_ptr
    ldr x4, [x0]
    str x4, [x19, #C_TMP_REC]
    ldr w0, [x19, #C_TMP_K]
    bl ibis_ptr
    add x1, x19, #C_TMP_REC
    ldr w15, [x19, #C_TMP_F]
    mov w14, #2000 * DECIM
    ldrsh w3, [x0]
    ldrsh w4, [x0, #2]
    ldrsh w5, [x0, #4]
    ldrsh w6, [x1]
    ldrsh w7, [x1, #2]
    ldrsh w8, [x1, #4]
    sub w6, w6, w3
    sub w7, w7, w4
    sub w8, w8, w5
    smull x6, w6, w15
    smull x7, w7, w15
    smull x8, w8, w15
    lsl x6, x6, #7
    lsl x7, x7, #7
    lsl x8, x8, #7
    sdiv x6, x6, x14
    sdiv x7, x7, x14
    sdiv x8, x8, x14
    add w3, w6, w3, lsl #7
    add w4, w7, w4, lsl #7
    neg w4, w4                       // image y points down
    add w5, w8, w5, lsl #7
    ldr w2, [x19, #C_TMP_T]
    PRINT t_ibis
    add w23, w23, #1
    cmp w23, #8
    b.lo j_ibis
    sub w25, w25, #1
    PRINT t_end
    add w22, w22, #1
    bl full
    cbz w0, j_frame
    b w_stopped
j_end:
    bl last
    cbnz w0, w_stopped
    mov w23, #0
    b w_finish
// ---- how a portion ends
w_stopped:                           // w0: 1 = recording or pictures, 2 = card error, 3 = enough for one job
    cmp w0, #2
    b.hi w_status                    // goes on at the next pass
    b.eq w_failed
w_pause:                             // stays in the queue and goes on where it was
    INC C_ABORTS, w0, x19
    str wzr, [x19, #C_SETTLE]
    b w_status
w_no_card:                           // the clips wait until it is back; that is no try
    mov w0, #1
    str w0, [x19, #C_CARD]
    mov w0, #NO_CARD
    str w0, [x19, #C_SETTLE]
    b w_exit
w_failed:                            // once more from the beginning
    str xzr, [x19, #C_POS]
    str wzr, [x19, #C_SETTLE]
    INC C_FAILS, w0, x19
    cmp w0, #TRIES
    b.lo w_status
    adr x1, f_jsonl                  // better an empty file than half of one
    bl path
    add x0, x19, #C_PATH
    mov x1, x24
    mov w2, #0
    ldr w23, [x19, #C_LAST_ERR]      // of the last try: WRITE failed or wrote less than asked, or the name was refused
    CALL WRITE_FILE
    mov w22, #0
    mov w0, #0xC                     // what WRITE gives for every error
    movk w0, #0x8000, lsl #16
    cmp w23, w0
    ccmp w23, #0, #0, ne
    mov w23, #8
    mov w0, #11
    csel w23, w0, w23, ge
w_finish:                            // w23 result. Note it, then free the clip's memory and queue slot, in an order that may
    ldr w0, [x20, #D_NUM]            // be cut off anywhere
    str w0, [x19, #C_LAST]
    str w23, [x19, #C_RESULT]
    str w22, [x19, #C_LAST_FRAMES]
    ldr w0, [x20, #D_FLAGS]
    cbnz w23, 1f                     // x21 = profile only if the checks passed
    ldrb w1, [x21, #P_GUESS]
    orr w0, w0, w1, lsl #F_ESTIMATED
1:  str w0, [x19, #C_LAST_FLAGS]
    ldr x0, [x20, #D_T_LAST]         // time of the samples - their number x 2 ms
    ldr x1, [x20, #D_T_FIRST]
    sub x0, x0, x1
    ldr w1, [x20, #D_N]
    sub w1, w1, #1
    mov w2, #TICKS & 0xffff
    smsubl x0, w1, w2, x0
    mov x1, #24
    sdiv x0, x0, x1
    str w0, [x19, #C_LAST_DRIFT]
    ldr w0, [x29, #0x60]
    SLOT 1, 0, C_END, 4, x19
    ldp w0, w2, [x1, #8]
    str w0, [x19, #C_LAST_GAP]
    str w2, [x19, #C_LAST_CLAMPED]
    ldr x1, [x1]
    mrs x0, cntvct_el0
    sub x0, x0, x1
    mov w1, #24000
    udiv x0, x0, x1
    str w0, [x19, #C_LAST_MS]
    cbnz w23, 1f
    INC C_CLIPS, w0, x19
    b 2f
1:  INC C_LOST, w0, x19
2:  ldr w0, [x20, #D_G_START]
    ldr w1, [x20, #D_N]
    add w0, w0, w1
    str w0, [x19, #C_G_R]
    ldr w0, [x20, #D_I_START]
    ldr w1, [x20, #D_I_N]
    add w0, w0, w1
    str w0, [x19, #C_I_R]
    str wzr, [x19, #C_FAILS]
    str wzr, [x19, #C_NOMOV]
    str wzr, [x19, #C_SETTLE]
    str wzr, [x19, #C_SAVED]
    str xzr, [x19, #C_POS]
    dmb ish
    str wzr, [x20]
    dmb ish
    ldr w0, [x29, #0x60]             // not INC: the 1 Hz hook may have done it if this job stood still here
    add w0, w0, #1
    str w0, [x19, #C_TAIL]
    .endif
// ---- status file
w_status:
    ldr w0, [x19, #C_SAVED]
    cbnz w0, w_exit
    bl busy
    cbnz x0, w_exit
    mov w0, #1                       // before looking at the values: a later change asks for it again
    str w0, [x19, #C_SAVED]
    dmb ish
    .ifdef CHECK
    add x24, x19, #C_STATUS          // the text buffer is being watched
    .else
    ldr x24, =TEXT                   // C_STATUS stays the text on the card until this one is there: same_card compares them
    .endif
    mov w25, #0
    ldr x20, =GYRO
    ldrb w2, [x20]
    PRINT t_state
    bl k60_text
    ldr w0, [x19, #C_MEM]
    adr x2, t_ok
    adr x4, t_bad
    .ifdef CHECK
    ldr w1, [x19, #C_CHANGED]
    orr w0, w0, w1
    cmp w0, #0
    csel x2, x2, x4, eq
    ldr w3, [x19, #C_ROUNDS]
    ldr w4, [x19, #C_CHANGED]
    ldr w5, [x19, #C_RECS]
    PRINT t_check
    ldr w0, [x19, #C_CHANGED]
    cbz w0, 3f
    ldr w2, [x19, #C_FIRST]
    PRINT t_first
3:  PRINT t_line_end
    .else
    cmp w0, #0
    csel x2, x2, x4, eq
    PRINT t_mem
    ldr w3, [x19, #C_LAST]
    cbz w3, 1f
    and w2, w3, #0xffff
    lsr w3, w3, #16
    ldr w4, [x19, #C_RESULT]
    adr x5, reasons
    ldrh w6, [x5, w4, uxtw #1]
    add x5, x5, x6
    ldr w6, [x19, #C_LAST_FRAMES]
    PRINT t_clip
    ldr w2, [x19, #C_LAST_GAP]
    mov w3, #2400
    udiv w2, w2, w3
    mov w4, #10
    udiv w5, w2, w4
    msub w3, w5, w4, w2
    mov w2, w5
    ldr w4, [x19, #C_LAST_MS]
    ldr w5, [x19, #C_LAST_DRIFT]
    PRINT t_times
    ldr w2, [x19, #C_LAST_CLAMPED]
    cbz w2, 3f
    PRINT t_clamped
3:  ldr w2, [x19, #C_LAST_FLAGS]
    orr w2, w2, w2, lsr #F_IBIS_TRUNC
    tbz w2, #F_TRUNC, 4f
    PRINT t_cut
4:  ldr w2, [x19, #C_LAST_FLAGS]
    tbz w2, #F_GUESSED, 5f
    PRINT t_guessed
5:  ldr w2, [x19, #C_LAST_FLAGS]
    tbz w2, #F_ESTIMATED, 2f
    PRINT t_estimated
    b 2f
1:  PRINT t_none
2:  ldr w2, [x19, #C_HEAD]
    ldr w3, [x19, #C_TAIL]
    sub w2, w2, w3
    ldr w3, [x19, #C_CLIPS]
    ldr w4, [x19, #C_LOST]
    ldr w5, [x19, #C_SKIPPED]
    PRINT t_counts
    .endif
    dsb sy
    adr x0, f_status
    mov x1, x24
    mov w2, w25
    CALL WRITE_FILE
    cmp w0, w25
    .ifdef CHECK
    b.eq 4f
    .else
    b.ne 2f
    add x1, x19, #C_STATUS           // with the 0 at its end
1:  ldrb w0, [x24], #1
    strb w0, [x1], #1
    cbnz w0, 1b
    b 4f
2:
    .endif
    bl busy
    cbnz x0, 5f
    INC C_STAT_TRY, w0, x19
    cmp w0, #STATUS_TRIES
    b.lo 5f
4:  str wzr, [x19, #C_STAT_TRY]      // written, or given up until something changes
    b w_exit
5:  str wzr, [x19, #C_SAVED]
w_exit:
    dmb ish
    str wzr, [x19, #C_BUSY]
    ldp x19, x20, [sp, #0x10]
    ldp x21, x22, [sp, #0x20]
    ldp x23, x24, [sp, #0x30]
    ldp x25, x26, [sp, #0x40]
    ldp x27, x28, [sp, #0x50]
    ldp x29, x30, [sp], #0x70
    mov w0, #0
    ret

// The 3K 60p part of the status file. x20 = GYRO. Changes w21-w23
k60_text:
    stp x29, x30, [sp, #-0x10]!
    add x21, x19, #K_PREV
    ldrb w2, [x20, #1]
    ldr w3, [x19, #C_K60]
    ldrb w4, [x21, #K_WHY - K_PREV]
    ldr w5, [x19, #C_MEM]
    cbz w5, 5f
    cbnz w3, 5f
    mov w4, #8                       // since then the code was changed: that decides now
5:  cmp w4, #8
    csel w4, w4, wzr, ls
    cmp w4, #1
    b.hi 1f
    b.eq 2f
    cbnz w3, 3f                      // in place
    mov w4, #9                       // no look yet
    b 3f
1:  cmp w4, #6
    b.ne 3f
    cbnz w2, 3f                      // K_WHY is of the last choice, the row may have changed since: 6 without it is 1,
    mov w4, #1
    b 3f
2:  cbz w2, 3f                       // and 1 with it is 6
    mov w4, #6
3:  adr x5, whys
    ldrh w6, [x5, w4, uxtw #1]
    add x5, x5, x6
    cmp w4, #9                       // is a 0 as well
    csel w4, w4, wzr, ne
    PRINT t_k60
    ldrb w2, [x21, #K_RESELECT - K_PREV]
    adr x3, r0
    adr x4, t_reselect
    cmp w2, #0
    csel x3, x3, x4, eq
    ldr w4, [x21, #K_RECSET - K_PREV]
    PRINT t_k60_more
    ldrb w2, [x21, #K_FREED - K_PREV]
    cbz w2, 4f
    PRINT t_freed
4:  ldp x29, x30, [sp], #0x10
    ret

busy:                                // -> x0 not 0 while a clip is recorded or still pictures are processed; uses x0-x3
    ldr x1, =RECORDING
    ldrb w0, [x1]
    cmp w0, #1
    cset w0, eq
    ldr x1, =PICTURES
    add x2, x1, #0x100
1:  ldr x3, [x1], #8
    orr x0, x0, x3
    cmp x1, x2
    b.lo 1b
    ret
    .ifndef CHECK
gyro_ptr:                            // w0 sample of the clip -> x0 address; uses x0-x2
    ldr w1, [x20, #D_G_START]
    add w0, w0, w1
    ldr w1, =CAP
    udiv w2, w0, w1
    msub w0, w2, w1, w0
    add w0, w0, w0, lsl #1
    ldr x1, =RING
    add x0, x1, x0, lsl #1
    ret
ibis_ptr:                            // w0 record of the clip -> x0 address; uses x0-x2
    ldr w1, [x20, #D_I_START]
    add w0, w0, w1
    ldr w1, =ICAP
    udiv w2, w0, w1
    msub w0, w2, w1, w0
    ldr x1, =IRING
    add x0, x1, x0, lsl #3
    ret
frame_start:                         // w0 frame -> w0 time of its first row in us; uses x0, x1
    ldr w1, [x21, #P_DEN]
    umull x0, w0, w1
    ldr w1, =1000000
    mul x0, x0, x1
    ldr w1, [x21, #P_NUM]
    add x0, x0, x1, lsr #1
    udiv x0, x0, x1
    ldr w1, [x21, #P_READOUT]
    sub w0, w0, w1, lsr #1
    ret
lag_us:                              // -> w0; uses w0, w1
    ldr w0, [x19, #C_LAG]
    mov w1, #24
    udiv w0, w0, w1
    ret
frame_fits:                          // w22 frame -> w26, w27 its start and the next one's, w0 1 = all its data is there; x0-x4
    stp x29, x30, [sp, #-0x10]!
    mov w0, w22
    bl frame_start
    mov w26, w0
    add w0, w22, #1
    bl frame_start
    mov w27, w0
    bl lag_us
    add w1, w27, w0
    mov w2, #2000
    udiv w3, w1, w2
    add w3, w3, #1
    ldr w4, [x20, #D_N]
    mov w0, #0
    cmp w3, w4
    b.hs 1f
    ldr w3, [x21, #P_LATE]
    add w1, w1, w3
    mov w2, #2000 * DECIM
    udiv w3, w1, w2
    add w3, w3, #2
    ldr w4, [x20, #D_I_N]
    cmp w3, w4
    cset w0, lo
1:  ldp x29, x30, [sp], #0x10
    ret
same_card:                           // -> w0: 0 = the status file is the one written last, 1 = no usable card, 2 = another card
    stp x29, x30, [sp, #-0x20]!
    adr x0, f_status
    mov x1, x24
    mov w2, #0x400
    CALL READ_FILE
    add x1, x19, #C_STATUS
    mov w2, #0
    tbnz w0, #31, 2f
1:  ldrb w3, [x1, x2]
    cmp w2, w0
    b.eq 3f
    ldrb w4, [x24, x2]
    add w2, w2, #1
    cmp w3, w4
    b.eq 1b
    b 4f
3:  mov w0, #0
    cbz w3, 5f
4:  mov w0, #2
    b 5f
2:  ldrb w3, [x1, x2]                // cannot be read: if it can be written now, it was not there
    cbz w3, 3f
    add w2, w2, #1
    b 2b
3:  str w2, [sp, #0x10]
    adr x0, f_status
    CALL WRITE_FILE
    ldr w2, [sp, #0x10]
    cmp w0, w2
    mov w0, #1
    cinc w0, w0, eq
5:  ldp x29, x30, [sp], #0x20
    ret
item:                                // -> w22 the item the file goes on with; uses w0
    ldr w22, [x19, #C_POS + 4]
    and w22, w22, #0xffffff
    ret
path:                                // x1 format -> name of the clip's file in C_PATH
    stp x29, x30, [sp, #-0x10]!
    ldr w4, [x20, #D_NUM]
    and w2, w4, #0xffff
    mov w3, w2
    lsr w4, w4, #16
    add x0, x19, #C_PATH
    CALL SPRINTF
    ldp x29, x30, [sp], #0x10
    ret
full:                                // a piece together: write it -> w0 0 = go on, else as w_stopped
    mov w1, #PIECE
    mov w0, #0
    cmp w25, w1
    b.hs 1f
    ret
1:  stp x29, x30, [sp, #-0x10]!
    bl put
    cbnz w0, 2f
    INC C_PIECES, w1, x19
    cmp w1, #PIECES
    b.lo 2f
    mov w0, #3
2:  ldp x29, x30, [sp], #0x10
    ret
// The last piece, then look at the size once more: the stock CLOSE does not report errors. -> w0 as w_stopped
last:
    stp x29, x30, [sp, #-0x50]!      // as in put
    bl put
    cbnz w0, 5f
    bl busy
    cbnz x0, p_busy
    bl open_end
    tbnz w0, #31, p_bad
    add x0, sp, #0x20
    CALL CLOSE
    ldr w0, [sp, #0x10]
    ldr w1, [x19, #C_POS]
    cmp w0, w1
    b.ne p_bad
    mov w0, #0
5:  ldp x29, x30, [sp], #0x50
    ret
open_end:                            // opens the clip's file -> w0 and + 0x10 of the caller's frame: its size, or w0 negative = not open
    stp x29, x30, [sp, #-0x10]!
    add x0, sp, #0x30
    add x1, x19, #C_PATH
    mov w2, #3
    mov w3, #1
    CALL OPEN
    tbnz w0, #31, 1f
    add x0, sp, #0x30
    mov x1, #0
    mov w2, #2
    CALL SEEK
    str w0, [sp, #0x20]
    mov w0, #0
1:  ldp x29, x30, [sp], #0x10
    ret
// Write the text and note size and next item together. A file that does not have the size noted last is not ours any more:
// a job was cut off inside the append, or between the append and the note. -> w0 as w_stopped
put:
    mov w0, #0
    cbnz w25, 1f
    ret
1:  stp x29, x30, [sp, #-0x50]!      // + 0x10 result, + 0x20 handle
    bl busy
    cbnz x0, p_busy
    dsb sy
    ldr w0, [x19, #C_POS]
    cbnz w0, 2f
    add x0, x19, #C_PATH
    mov x1, x24
    mov w2, w25
    CALL WRITE_FILE
    b 4f
2:  bl open_end
    tbnz w0, #31, p_bad
    ldr w0, [sp, #0x10]
    ldr w1, [x19, #C_POS]
    cmp w0, w1
    b.ne 3f
    add x0, sp, #0x20
    mov x1, x24
    mov w2, w25
    CALL WRITE
    str w0, [sp, #0x10]
    add x0, sp, #0x20
    CALL CLOSE
    ldr w0, [sp, #0x10]
4:  cmp w0, w25
    b.ne p_bad
    ldr x0, [x19, #C_POS]
    and x1, x0, #0xff00000000000000
    add w0, w0, w25
    orr x0, x0, x1
    orr x0, x0, x22, lsl #32
    dmb ish
    str x0, [x19, #C_POS]
    str wzr, [x19, #C_AGE]           // a slow job, not one that was cut off
    mov w25, #0
    mov w0, #0
    b 5f
3:  add x0, sp, #0x20
    CALL CLOSE
    ldr w0, [sp, #0x10]
p_bad:
    str w0, [x19, #C_LAST_ERR]
    bl busy
    cbnz x0, p_busy                  // a recording got in the way: does not count
    mov w0, #2
    b 5f
p_busy:
    mov w0, #1
5:  ldp x29, x30, [sp], #0x50
    ret
    .ifdef RAW
next_file:                           // w1 file
    lsl x1, x1, #56
    str x1, [x19, #C_POS]
    ret
ibs_head:                            // uses x0-x5
    add x5, x24, #0x80
    mov x0, x24
1:  stp xzr, xzr, [x0], #16
    cmp x0, x5
    b.lo 1b
    mov w25, #0x80
    ldr x0, =0x0032534942493953      // "S9IBIS2"
    mov w1, #0x80
    movk w1, #8, lsl #16
    str x0, [x24]
    mov w2, #DECIM
    stp w1, w2, [x24, #0x08]
    ldr w3, [x20, #D_I_N]
    str w3, [x24, #0x10]
    ldr w0, [x20, #D_FLAGS]
    and w1, w0, #1 << F_IBIS_TRUNC
    str w1, [x24, #0x18]
    ubfx w1, w0, #F_BAD, #1
    str w1, [x24, #0x54]
    ldr x0, [x20, #D_T_FIRST]
    ldr x1, [x20, #D_T_LAST]
    str x0, [x24, #0x20]
    str x0, [x24, #0x30]
    sub x1, x1, x0                   // time of the last record = first + span * (records - 1) * DECIM / (samples - 1)
    sub w3, w3, #1
    mul w3, w3, w2
    mul x1, x1, x3
    ldr w3, [x20, #D_N]
    sub w3, w3, #1
    udiv x1, x1, x3
    add x1, x1, x0
    str x1, [x24, #0x28]
    ldr w0, [x19, #C_LAG]
    str w0, [x24, #0x40]
    ldr w0, [x19, #C_TAIL]
    SLOT 1, 0, C_END, 4, x19
    ldp w0, w1, [x1, #8]
    str w0, [x24, #0x50]
    str w1, [x24, #0x68]
    ldr w0, [x20, #D_NUM]
    and w1, w0, #0xffff
    lsr w0, w0, #16
    stp w1, w0, [x24, #0x58]
    mov w0, #7
    movk w0, #4, lsl #16
    mov w1, #1
    stp w0, w1, [x24, #0x60]
    ret
    .endif

// ==== about 500 times a second. Uses x9-x17 only, but for the start of a clip. w12 recording now, w15 at the previous call ====
hook_live:
    ldr x9, =CTL
    mrs x13, cntvct_el0
    INC C_CALLS
    ldr x11, =RECORDING
    ldrb w12, [x11]
    cmp w12, #1
    cset w12, eq
    ldr w15, [x9, #C_PREV]
    add w14, w12, #1
    str w14, [x9, #C_PREV]
    ldr x14, [x9, #C_T_PREV]
    str x13, [x9, #C_T_PREV]
    ldr w10, [x9, #C_CUR]
    cbz w10, l_number
    cbz w12, 1f
    sub x14, x13, x14                // longest gap between two samples of the clip
    mov w10, #-1
    cmp x14, x10
    csel x14, x14, x10, ls
    ldr w11, [x9, #C_MAX_DT]
    cmp w14, w11
    b.ls l_number
    str w14, [x9, #C_MAX_DT]
    b l_number
1:  ldr w14, [x9, #C_HEAD]           // recording ended: the newest clip is complete
    sub w14, w14, #1
    SLOT 11, 14, C_END, 4
    ldr w10, [x9, #C_MAX_DT]
    str x13, [x11]
    ldr w17, [x9, #C_CLAMPED]
    stp w10, w17, [x11, #8]
    add x11, x9, #C_QUEUE
    add x11, x11, x14, lsl #6
    mov w14, #2
    dmb ish
    str w14, [x11]
    str wzr, [x9, #C_CUR]
l_number:                            // has the camera advanced its clip number?
    ldr x11, =CLIPNUM
    ldrh w14, [x11]
    ldrh w16, [x11, #2]
    orr w14, w14, w16, lsl #16
    ldr w16, [x9, #C_NUM]
    cmp w14, w16
    b.eq l_number_done
    str w14, [x9, #C_NUM]            // w14 new number: it belongs to the oldest ended clip without a name
    ldr w16, [x9, #C_TAIL]
    mov w17, #0                      // 1 once given away
l_scan:                              // at most 8 turns, whatever is in C_HEAD and C_TAIL
    ldr w10, [x9, #C_HEAD]
    sub w10, w10, w16
    sub w10, w10, #1
    cmp w10, #8
    b.hs l_number_done
    mov w10, w16
    SLOT 11, 10, C_QUEUE, 6
    add w16, w16, #1
    ldr w10, [x11]
    cmp w10, #2
    b.hi l_scan
    b.lo 1f
    cbnz w17, 2f
    str w14, [x11, #D_NUM]
    mov w10, #3
    dmb ish
    str w10, [x11]
    mov w17, #1
    b l_scan
1:  cbz w10, l_scan
    cbnz w17, 2f                     // nobody else waits for a number: the clip being recorded was split
    ldr w10, [x11, #D_FLAGS]
    orr w10, w10, #1 << F_SPLIT
    str w10, [x11, #D_FLAGS]
2:  str w14, [x11, #D_PREV]          // a later clip: this is now the number before it
    b l_scan
l_number_done:
    cbz w12, l_out
    ldr w10, [x9, #C_CUR]
    cbnz w10, l_capture
    cmp w15, #2
    b.eq l_out                       // this recording was already turned down
    ldr x11, =GYRO
    ldrb w14, [x11]
    cmp w14, #1
    b.ne l_out                       // switched off
    ldr w14, [x9, #C_MEM]
    cbnz w14, l_out
    ldr w10, [x9, #C_HEAD]
    ldr w16, [x9, #C_TAIL]
    sub w16, w10, w16
    cmp w16, #8
    b.hs l_skip
    ldr w16, [x9, #C_G_W]
    ldr w17, [x9, #C_G_R]
    sub w17, w16, w17
    ldr w14, =CAP
    sub w17, w14, w17
    cmp w17, #1000                   // 2 s of memory
    b.lt l_skip
    ldr x11, =DRIVE
    ldrb w14, [x11]
    cmp w14, #'a'
    b.ne l_skip
    mov w14, w10
    SLOT 11, 14, C_EXTRA, 4
    str xzr, [x11]
    str wzr, [x11, #8]
    stp x0, x1, [sp, #-0x20]!        // QUALITY uses nothing but x0-x2
    stp x2, x30, [sp, #0x10]
    mov w0, #0
    CALL QUALITY
    strh w0, [x11, #12]
    ldp x2, x30, [sp, #0x10]
    ldp x0, x1, [sp], #0x20
    ldr w17, [x9, #C_K60]
    strh w17, [x11, #14]
    ldr w16, [x9, #C_G_W]            // x16 held the address of QUALITY
    add x11, x9, #C_QUEUE
    add x11, x11, x14, lsl #6
    cmp w15, #1
    cset w14, eq
    str w14, [x11, #D_EDGE_OK]       // saw the recording start, so the first sample is at its start
    str w16, [x11, #D_G_START]
    str wzr, [x11, #D_N]
    str x13, [x11, #D_T_FIRST]
    str x13, [x11, #D_T_LAST]
    ldr w14, [x9, #C_I_W]
    str w14, [x11, #D_I_START]
    str wzr, [x11, #D_I_N]
    ldr w14, [x9, #C_NUM]
    str w14, [x11, #D_PREV]
    str wzr, [x11, #D_NUM]
    str wzr, [x11, #D_FLAGS]
    str wzr, [x11, #D_WAIT]
    str xzr, [x11, #D_FRAME]
    str wzr, [x9, #C_PHASE]
    str wzr, [x9, #C_MAX_DT]
    str wzr, [x9, #C_CLAMPED]
    mov w14, #1
    str w14, [x11]
    dmb ish
    add w10, w10, #1
    str w10, [x9, #C_HEAD]
    dmb ish                          // the frame hook looks at C_CUR, then at C_HEAD
    str w14, [x9, #C_CUR]
    b l_capture
l_skip:
    INC C_SKIPPED
    str wzr, [x9, #C_SAVED]
    b l_out
l_capture:                           // x12 clip, w17 valid
    ldr w14, [x9, #C_HEAD]
    sub w14, w14, #1
    SLOT 12, 14, C_QUEUE, 6
    ldr x11, =SETTINGS
    ldrb w14, [x11, #0xED1]          // E-Stabilization (Video): 1 = OFF
    eor w14, w14, #1
    ldrb w15, [x11, #0xBA6]          // Boost I.S. (Video): bit 0
    and w15, w15, #1
    orr w14, w14, w15
    ldrb w15, [x11, #0xFA3]          // Crop Zoom (Video)
    orr w14, w14, w15
    ldrb w15, [x11, #0xF97]          // Hybrid Zoom (Video)
    orr w14, w14, w15
    ldrb w15, [x11, #0xA3A]          // Live Cropping
    orr w14, w14, w15
    cbz w14, 1f
    FLAG F_MOVED
1:  mov w14, #0                      // an invalid sample is stored as zeros so the time grid holds
    mov w15, #0
    mov w16, #0
    mov w17, #0
    ldr x11, =BIS_PTR
    ldr x11, [x11]
    ldr x10, =BIS
    cmp x11, x10
    b.eq 2f
    FLAG F_BAD
    mov w14, #0
    b l_gyro
2:  mov w17, #1
    ldr w14, [x10, #0x428]
    ldr w15, [x10, #0x42C]
    ldr w16, [x10, #0x430]
    SAT w14, 12
    SAT w15, 12
    SAT w16, 12
l_gyro:
    str w17, [x9, #C_VALID]
    ldr w11, [x12, #D_FLAGS]
    tbnz w11, #F_TRUNC, l_out        // once cut it stays cut, even if an older clip has made room since
    ldr w10, [x9, #C_G_W]
    ldr w11, [x9, #C_G_R]
    sub w11, w10, w11
    ldr w17, =CAP
    cmp w11, w17
    b.hs l_full
    udiv w11, w10, w17
    msub w11, w11, w17, w10
    add w11, w11, w11, lsl #1
    ldr x17, =RING
    add x11, x17, x11, lsl #1
    strh w14, [x11]
    strh w15, [x11, #2]
    strh w16, [x11, #4]
    str x13, [x12, #D_T_LAST]
    INC D_N, w14, x12
    dmb ish
    add w10, w10, #1
    str w10, [x9, #C_G_W]
    ldr w14, [x9, #C_PHASE]
    cbz w14, l_ibis
    sub w14, w14, #1
    str w14, [x9, #C_PHASE]
    b l_out
l_full:
    FLAG F_TRUNC
    b l_out
l_ibis:
    mov w14, #DECIM - 1
    str w14, [x9, #C_PHASE]
    ldr w14, [x12, #D_FLAGS]
    tbnz w14, #F_IBIS_TRUNC, l_out
    ldr w13, [x9, #C_I_W]
    ldr w14, [x9, #C_I_R]
    sub w14, w13, w14
    ldr w16, =ICAP
    cmp w14, w16
    b.lo 1f
    FLAG F_IBIS_TRUNC
    b l_out
1:  udiv w14, w13, w16
    msub w13, w14, w16, w13          // slot
    ldr w17, [x9, #C_VALID]
    mov w14, #0
    mov w15, #0
    mov w16, #0
    cbz w17, 2f
    ldr x10, =BIS
    ldr w14, [x10, #0x2FC]
    ldr w15, [x10, #0x300]
    ldr w16, [x10, #0x304]
    ldr w17, [x10, #0x4FC]
    SAT w14, 7
    SAT w15, 7
    SAT w16, 7
    lsr w17, w17, #4
    mov w11, #0xffff
    cmp w17, w11
    csel w17, w17, w11, ls
2:  ldr x11, =IRING
    add x11, x11, x13, lsl #3
    strh w14, [x11]
    strh w15, [x11, #2]
    strh w16, [x11, #4]
    strh w17, [x11, #6]
    INC D_I_N, w14, x12
    dmb ish
    INC C_I_W
l_out:
    adrp x1, start + LIVE_SITE - BLOB              // displaced instruction
    b start + LIVE_SITE + 4 - BLOB

// ==== once per recorded frame. Uses x9-x14 only ====
hook_frame:
    stp x19, x20, [sp, #-0x40]!      // displaced instruction
    ldr x9, =CTL
    INC C_FRAMES, w10
    ldr w10, [x9, #C_CUR]
    cbz w10, 2f
    dmb ishld
    ldr w10, [x9, #C_HEAD]
    sub w10, w10, #1
    SLOT 11, 10, C_QUEUE, 6
    add x13, x9, #C_EXTRA
    add x13, x13, x10, lsl #4
    mrs x12, cntvct_el0
    ldr x14, [x11, #D_FRAME]
    cbnz x14, 1f
    ldr x14, [x11, #D_T_FIRST]
    sub x14, x12, x14
    ldr x10, =FIRST_MIN
    cmp x14, x10
    b.lo 2f                          // still the previous recording's last frames
    str x12, [x11, #D_FRAME]
1:  str x12, [x13]
    INC 8, w10, x13
2:  b start + FRAME_ON - BLOB
    .endif

    .ltorg
// ==== constants. Texts for the stock sprintf ====
    .ifndef CHECK
    .balign 4
// One entry per movie mode: made by video_blob.py from video_profiles.json, the only place for these values.
profiles:
    .include "profiles.inc"
t_head: .ascii "{\"magicString\":\"GyroflowProtobuf\",\"protocolVersion\":1,\"header\":{\"camera\":{\"cameraBrand\":\"Panasonic\","
    .ascii "\"cameraModel\":\"DC-S9\",\"pixelPitchXNm\":5980,\"pixelPitchYNm\":5980,\"sensorPixelWidth\":5952,\"sensorPixelHeight\":3968,"
    .ascii "\"imuOrientation\":\"xyZ\"},\"clip\":{\"frameWidth\":%d,\"frameHeight\":%d,\"recordFrameRate\":%s,\"sensorFrameRate\":%s,"
    .ascii "\"fileFrameRate\":%s,\"imuSampleRate\":500,\"pixelAspectRatio\":1.0,\"frameReadoutTimeUs\":%d,"
    .asciz "\"frameReadoutDirection\":\"TopToBottom\"}},\"frame\":{"
t_pre: .asciz "{\"magicString\":\"GyroflowProtobuf\",\"protocolVersion\":1,\"frame\":{"
t_frame: .asciz "\"startTimestampUs\":%d,\"endTimestampUs\":%d,\"frameNumber\":%d,%s,\"imu\":["
t_crop: .asciz "\"cropX\":%d,\"cropY\":%d,\"cropWidth\":%d,\"cropHeight\":%d"
t_imu: .asciz "{\"sampleTimestampUs\":%d,\"gyroscopeX\":%de-6,\"gyroscopeY\":%de-6,\"gyroscopeZ\":%de-6},"
t_mid: .asciz "],\"ibis\":["
t_ibis: .asciz "{\"sampleTimestampUs\":%d,\"shiftXNm\":%d,\"shiftYNm\":%d,\"rollAngleDegrees\":%de-6},"
t_end: .asciz "]}}\n"
f_mov: .asciz "a:\\DCIM\\%03d_PANA\\P%03d%04d.MOV"
f_jsonl: .asciz "a:\\DCIM\\%03d_PANA\\P%03d%04d.JSONL"
    .ifdef RAW
f_gcsv: .asciz "a:\\DCIM\\%03d_PANA\\P%03d%04d.GCSV"
f_ibs: .asciz "a:\\DCIM\\%03d_PANA\\P%03d%04d.IBS"
t_gcsv: .ascii "GYROFLOW IMU LOG\nversion,1.3\nid,Panasonic_DC-S9_in_camera_logger\norientation,xyZ\n"
    .ascii "note,in-camera RAM logger; 500 Hz; source=LIVE; t0=FRAME0  \nvendor,Panasonic\nframe_readout_time,%s\n"
    .asciz "frame_readout_direction,0\ntscale,0.000001\ngscale,7.148868616168773e-05\nt,gx,gy,gz\n"
t_line: .asciz "%u,%d,%d,%d\n"
    .endif
t_state: .asciz "S9KVID 1 stage=2 gyro=%d"
t_mem: .asciz " mem=%s\n"
t_none: .asciz "clip=none"
t_clip: .asciz "clip=P%03d%04d result=%d%s frames=%d"
t_times: .asciz " maxgap=%d.%d ms=%u drift=%d"
t_clamped: .asciz " clamped=%d (faster than 134 deg/s, or stabiliser out of range)"
t_cut: .asciz " cut=1 (memory was full: only the first part of the clip is in the file)"
t_guessed: .asciz " guessed=1 (file number)"
t_estimated: .asciz " timing=estimated"
t_counts: .asciz " waiting=%d written=%d refused=%d missed=%d\n"
    .balign 2
reasons: .hword r0-reasons, r1-reasons, r2-reasons, r3-reasons, r4-reasons, r5-reasons, r6-reasons, r7-reasons, r8-reasons, r9-reasons
    .hword r10-reasons, r11-reasons, r12-reasons
r1: .asciz " (no profile for this recording mode)"
r2: .asciz " (no JSONL for this mode: video_profiles.json)"
r3: .asciz " (start of the clip not seen, or clip too short)"
r4: .asciz " (frame rate does not fit the recording mode)"
r5: .asciz " (no valid stabiliser data)"
r6: .asciz " (samples are missing or the sample clock is off)"
r7: .asciz " (no MOV with this number: check Folder / File Settings)"
r8: .asciz " (card error, or no SDXC card: only exFAT takes .JSONL names)"
r9: .asciz " (file number changed during the clip: split file or a photo)"
r10: .asciz " (E-Stabilization, Boost, a video zoom or Live Cropping was on)"
r11: .asciz " (card full, or writing failed)"
r12: .asciz " (another card, S9KVID.TXT was changed, or switched off before it was written)"
    .else
t_state: .asciz "S9KVID 1 stage=2 check"
t_check: .asciz " mem=%s rounds=%d changed=%d rec=%d"
t_first: .asciz " first=1%08X"
t_line_end: .asciz "\n"
    .endif
// not in place because, by K_WHY of video60.S. "Turn the dial": the choice only counts when it is made anew
    .balign 2
whys: .hword r0-whys, y1-whys, y2-whys, y3-whys, y4-whys, y5-whys, y6-whys, y7-whys, y8-whys, y9-whys
r0: .byte 0
y1: .asciz " (3K 60p is OFF)"
y2: .asciz " (a photo was in process: wait for the card light, turn the dial to M and back)"
y3: .asciz " (Live Cropping is ON)"
y4: .asciz " (a camera value is unexpected: nothing was changed, 3K 60p was set to OFF)"
y5: .asciz " (a value was lost, stock again: turn the dial to M and back)"
y6: .asciz " (chosen before: turn the dial to M and back once)"
y7: .asciz " (not on video with MOV 4K 60p 420/10-L)"
y8: .asciz " (this program was changed in memory: take out card and battery)"
y9: .asciz " (not checked yet)"
t_k60: .asciz " k60=%d applied=%d why=%d%s"
t_k60_more: .asciz " reselect=%d%s recset=%d"
t_reselect: .asciz " (choose the quality again before recording)"
t_freed: .asciz " freed=%d (left over from switching off)"
t_ok: .asciz "ok"
t_bad: .asciz "bad"
f_status: .asciz "A:\\S9KVID.TXT"
    .balign 8
    .include "video60.S"
    .balign 8
sum: .quad 0                         // checksum of everything above, filled in by video_blob.py
blob_end:
