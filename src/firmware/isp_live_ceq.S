/* 3.2-f3 MAIN: final CEQ writers shared by a full monitor restart and
 * 3d8110. 3d77b8 saved r4-r7 and lr. r4 = ctx, r6 = kind, r0 = sp+4,
 * r1 = bank. No scratch RAM, extra stack, waits or module dependencies. */
.arm
.text
.balign 4
.macro monitor_only fallback
    orrs    ip, r6, r1
    ldreq   ip, [r4, #0x148]
    cmpeq   ip, #0
    bne     \fallback
#ifdef TNCS_F3
    ldr     ip, [r4, #0x44]
    tncs_mode ip
    bne     \fallback
#endif
    ldr     ip, [r4, #0x10]
    cmp     ip, #5
    beq     \fallback
    ldr     ip, =0xc1401123
    ldrb    ip, [ip]
    cmp     ip, #0
    bne     \fallback
.endm

.global live_ceq
live_ceq:
    monitor_only stock_ceq
    ldr     ip, [r0, #8]
    tst     ip, #3
    beq     stock_ceq
    ldr     ip, =0x30210020
    ldr     ip, [ip]
    tst     ip, #0x100000
    beq     stock_ceq
    /* Both tables are active. Raise nodes from 23 down to 0 before
     * the native ascending stores lower the remaining nodes. The last
     * eight nodes of each plane are not contiguous with the first 16. */
    mov     r7, lr
    add     r0, sp, #4
    add     r0, r0, #0x218
    ldr     r1, =0x30211f28
    mov     r2, #8
    bl      raise_nodes
    add     r0, sp, #0xe0
    ldr     r1, =0x30211de8
    mov     r2, #16
    bl      raise_nodes
    add     r0, sp, #0x27c
    ldr     r1, =0x30211f88
    mov     r2, #8
    bl      raise_nodes
    add     r0, sp, #0x1a0
    ldr     r1, =0x30211ea8
    mov     r2, #16
    bl      raise_nodes
    mov     lr, r7
    add     r0, sp, #4
    mov     r1, #0
    b       stock_ceq
raise_nodes:
    ldr     r3, [r0, #-4]!
    ldr     ip, [r1, #-4]!
    cmp     r3, ip
    strhi   r3, [r1]
    subs    r2, r2, #1
    bne     raise_nodes
    bx      lr

.global live_curves
live_curves:
    monitor_only stock_tone
    /* Both native writers use 34 unpacked words and the same layout.
     * The next instruction after the pair restores the original frame. */
    add     r0, r0, #0x278
    ldr     r1, =0x30211f88
    bl      write_curve
    add     r0, sp, #0x4b0
    ldr     r1, =0x3021216c
    bl      write_curve
    mov     r0, #0
    b       curves_done
write_curve:
    ldr     r7, [r0], #4
    cmp     r7, #0
    beq     clear_curve
    ldr     r2, [r0], #4
    orr     r7, r7, r2, lsl #16
    ldr     r6, [r1]
    mov     r5, #4
1:  ldr     r2, [r0], #4
    cmp     r5, #32
    cmpne   r5, #68
    ldrne   r3, [r0], #4
    orrne   r2, r2, r3, lsl #16
    /* Keep an unchanged active curve on. Before the first changed
     * payload store, clear only its enable bit. Publish control last. */
    tst     r6, #1
    ldrne   r3, [r1, r5]
    cmpne   r3, r2
    bicne   r6, r6, #1
    strne   r6, [r1]
    str     r2, [r1, r5]
    add     r5, r5, #4
    cmp     r5, #72
    blo     1b
    str     r7, [r1]
    bx      lr
clear_curve:
    /* Only the flag is defined on this path. Never load the 33 stale
     * stack words, including the black level sharing the enable word. */
    mov     r2, #18
2:  str     r7, [r1], #4
    subs    r2, r2, #1
    bne     2b
    bx      lr
.ltorg
