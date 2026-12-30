/* 3.2-f3, task 357278. Only the 36e390 SetAE path reaches this site.
 * Do not stop the monitor while 35ae30 is still computing exposure, or
 * replace the separate high-speed RAW reconfiguration at 370a90. */
.arm
.text
.balign 4
.global live_half
live_half:
    /* Replay the original BLEQ, including its link address. */
    ldreq   lr, =half_done
    beq     stock_exposure_check
    push    {r0-r3, ip, lr}
    sub     sp, sp, #16
    mrs     ip, cpsr
    str     ip, [sp, #12]

    /* Ordinary single still, no scene, live monitor, no outstanding save. */
    cmp     r0, #0
    ldreq   r1, =0xc1469694
    cmpeq   r4, r1
    ldreq   r1, =0xc09bc0dc
    ldreq   r2, [r1]
    ldreq   r1, =0xc09b8088
    cmpeq   r2, r1
    ldreq   r1, =0xc14c76d2
    ldrbeq  r2, [r1]
    cmpeq   r2, #1
    ldreq   r1, =0xc1401123
    ldrbeq  r2, [r1]
    cmpeq   r2, #0
    ldrbeq  r2, [r1, #0x10]
    cmpeq   r2, #0
    bne     skip
    ldrb    r2, [r1, #10]
    cmp     r2, #0x7f
    cmpne   r2, #0
    ldreq   r1, =0xc1513908
    ldreq   r2, [r1]
    cmpeq   r2, #0
    ldreq   r2, [r1, #0xe5c]  /* zoom (c1514764) */
    cmpeq   r2, #0
    ldreq   r1, =0xc14098a0
    ldreq   r2, [r1]
    cmpeq   r2, #0
    ldreq   r1, =0xc1424b10
    ldreq   r2, [r1]
    cmpeq   r2, #0
    bne     skip

    /* AE programs M/P/A/S. The current, saved and target sensor modes
     * must agree; 35a054 and 35a210 interpret target zero as mode 8. */
    ldr     r2, [r4, #0x4c]
    sub     r2, r2, #1
    cmp     r2, #3
    bhi     skip
    /* Use the metered shutter, not the previous live-view value. Reject
     * sentinels and values outside 1/12500 s .. 60 s without clamping AE. */
    ldr     r2, [r4, #0x13c]
    sub     r2, r2, #80
    ldr     r1, =59999920
    cmp     r2, r1
    bhi     skip
    ldrh    r2, [r4, #0x88]
    cmp     r2, #1
    ldrbls  r2, [r4, #0xc0]
    cmpls   r2, #1
    bhi     skip
    ldr     r2, [r4, #0x2bc]
    cmp     r2, #0
    cmpne   r2, #8
    ldrbeq  r2, [r4, #0x30e]
    cmpeq   r2, #8
    ldreq   r1, =0xc1595420
    ldreq   r2, [r1]
    cmpeq   r2, #8
    bne     skip

    /* 2e5574(0) enables a wait loop at 2dc3a4. Don't introduce that wait
     * on half-press when the monitor is in this alternate state. */
    ldr     r1, =0xc145fdf4
    ldr     r2, [r1]
    cmp     r2, #0
    bne     skip

    /* Same event object and pending mask as 2dc294..2dc2b8. Query via
     * the RTOS, never write its flags directly or nest a second pause. */
    ldr     r0, =0xc09d99f8
    ldr     r0, [r0]
    mov     r1, sp
    bl      monitor_flag_info
    cmp     r0, #0
    bne     skip
    ldr     r2, [sp, #8]
    tst     r2, #0x20
    beq     skip
    ldr     r1, =0x4444
    tst     r2, r1
    ldreq   r1, =0xc15147c8
    ldreq   r2, [r1]
    cmpeq   r2, #1
    bne     skip

    /* Request the same downstream sync as 358d18. Restore the original
     * stack first. The factory 36e42c -> 370aac resumes after 35b0fc. */
    ldr     ip, [sp, #12]
    msr     cpsr_f, ip
    add     sp, sp, #16
    pop     {r0-r3, ip, lr}
    mov     r0, #1
    ldr     lr, =half_done
    b       monitor_sync
skip:
    ldr     ip, [sp, #12]
    msr     cpsr_f, ip
    add     sp, sp, #16
    pop     {r0-r3, ip, lr}
    b       half_done
.ltorg
