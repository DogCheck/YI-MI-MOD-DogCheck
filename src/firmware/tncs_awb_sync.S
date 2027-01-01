/* 3.2-f3, stills only. Neither tap writes to the live ISP. The existing
 * V57 result consumer owns the green channels and the Q9 -> Q8 conversion. */
.syntax unified
.arm
.text
.balign 4
#include "tncs_state.inc"
.equ SNAP, 108
.equ SNAP_TAG, 112
.equ SNAP_TIME, 116
.equ IIR_TAG, 120
.equ IIR_TIME, 124
.equ SECONDS, 0xc144eee0
.global wb_capture, wb_solve

/* 7d154: after the GUI saved the S2 argument, before capture can reset
 * bank 0. The displaced function sets r0=r1=1. No polling or RTOS calls. */
wb_capture:
    ldr ip, =state
    /* Invalidate a cancelled press even if the producer is still busy. */
    mov r1, #0
#ifdef TNCS_BURST_OFFSET
    b wb_invalidate
wb_lock:
#else
    str r1, [ip,#SNAP]
#endif
    mov r0, #1
    swp r1, r0, [ip]
    cmp r1, #0
    bne stock_s2
    automatic r0, finish_s2
    ldr r0, =0xc14c76d2
    ldrb r0, [r0]
    cmp r0, #1
    bne finish_s2
    ldr r0, =0xc1401123
    ldrb r0, [r0]
    cmp r0, #0
    bne finish_s2
    ldr r2, =0x30210730
    ldr r0, [r2]
    ldr r1, [r2,#4]
    ldr r3, [r2]
    cmp r0, r3
    ldreq r3, [r2,#4]
    cmpeq r1, r3
    bne finish_s2
    /* Reject channel reset (22d3a8) and out-of-range greens. */
    mov r2, r0, lsr #16
    mov r3, r1, lsl #16
    mov r3, r3, lsr #16
    sub r2, r2, #480
    sub r3, r3, #480
    cmp r2, #64
    cmpls r3, #64
    bhi finish_s2
    mov r0, r0, lsl #16
    mov r1, r1, lsr #16
    orr r0, r0, r1
    ldr r1, =0x01000100
    cmp r0, r1
    beq finish_s2
    ldr r2, =0xc1469728
    ldr r2, [r2]
    orr r2, r2, #0x5a000000
    ldr r3, =SECONDS
    ldr r3, [r3]
    str r3, [ip,#SNAP_TIME]
    str r2, [ip,#SNAP_TAG]
    str r0, [ip,#SNAP]         /* native R high, B low */
finish_s2:
    mov r0, #0
    str r0, [ip,#LOCK]
    b stock_s2

/* Called under the non-blocking solver lock. 36e8b8 builds the per-shot
 * context in r5: WB, preset override and mixed-flash flag. Consume once,
 * even if the exposure switched modes or a different profile was selected. */
.macro wb_choose
    ldr r8, [r11,#SNAP]
    ldr r9, [r11,#DEST]
    mov r3, #0
    str r3, [r11,#SNAP]
    str r3, [r11,#DEST]
    str r3, [r11,#SHOT_PAIR]
    automatic r3, wb_reset
    cmp r5, #0
    cmpne r6, #0
    beq wb_reset
    ldr r3, [r5,#0x134]       /* special WB path at 3c93ec */
    cmp r3, #4
    beq wb_reset
    ldr r3, =0xc1401123
    ldrb r3, [r3]
    cmp r3, #0
    ldreq r3, [r5,#0x130]
    cmpeq r3, #0
    ldrbeq r3, [r5,#0x138]
    cmpeq r3, #0
    ldrbeq r3, [r5,#0x158]
    cmpeq r3, #0
    bne wb_reset
    ldr r1, =0xc1469728
    ldr r1, [r1]
    ldr r3, [r5,#0x54]
    cmp r1, r3
    bne wb_reset
    orr r1, r1, #0x5a000000
    ldr r2, =SECONDS
    ldr r2, [r2]
#ifdef TNCS_BURST_OFFSET
    bl wb_history
#else
    ldr r3, [r11,#IIR_TAG]
#endif
    cmp r1, r3
    cmpeq r9, #0
    bne 2f
    ldr r3, [r11,#IIR_TIME]
    sub r3, r2, r3
    cmp r3, #2
    bls 3f
2:  mov r3, #0
    str r3, [r11,#PAIR]
3:  ldr r3, [r11,#SNAP_TAG]
    cmp r1, r3
    bne 4f
    ldr r3, [r11,#SNAP_TIME]
    sub r3, r2, r3
    cmp r3, #3
    bhi 4f
    mov r4, r8, lsr #16
    mov r5, r8, lsl #16
    mov r5, r5, lsr #16
    sub r2, r4, #225
    sub r3, r5, #225
    ldr r1, =875
    cmp r2, r1
    cmpls r3, r1
    bhi 4f
    /* The displayed gains are already filtered. Never average them with
     * a previous photograph or re-neutralize them using a transition grid. */
    mov r4, r4, lsl #1
    mov r5, r5, lsl #1
    b publish
wb_reset:
    mov r3, #0
    str r3, [r11,#PAIR]
    str r3, [r11,#IIR_TAG]
    b release
4:
.endm

.macro wb_remember
    ldr r1, =0xc1469728
    ldr r1, [r1]
    orr r1, r1, #0x5a000000
    ldr r2, =SECONDS
    ldr r2, [r2]
    str r1, [r11,#IIR_TAG]
#ifdef TNCS_BURST_OFFSET
    bl wb_commit
#else
    str r2, [r11,#IIR_TIME]
#endif
.endm

/* 3ce10c: replay 18fec8, then execute the new producer instead of also
 * running the old one. Stock statistics still return to 3ce114 exactly once. */
wb_solve:
    mov r1, r5
    mov r0, r4
    add lr, lr, #4
#include "tncs_awb.inc"

#ifdef TNCS_BURST_OFFSET
    /* Leave the independently linked movie and FHD slots in place. */
    .org TNCS_BURST_OFFSET
#include "tncs_burst.inc"
#endif
