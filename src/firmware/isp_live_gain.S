/* 3.2-f3 MAIN, ISP v1. No writable globals or module entry points.
 * 3d7fe0 is the BNE after the still/live split. r4 is the pass index,
 * r5 the kind, r6 the context, r7 the callback table, r10 the selector.
 * Neither the capture gain in ctx+70 nor the AE producer is redirected. */
.arm
.text
.balign 4
.global live_dispatch
live_dispatch:
    cmp     r5, #0
    ldreq   r0, [r6, #0x148]
    cmpeq   r0, #0
    bne     2f
#ifdef TNCS_V57
    ldr     r0, [r6, #0x44]
    tncs_mode r0
    bne     2f
#endif
    ldr     r0, [r6, #0x10]
    cmp     r0, #5
    beq     2f
    ldr     r0, =0xc1401123
    ldrb    r0, [r0]
    cmp     r0, #0
    bne     2f

    /* Moving SP even by 16 changes vendor scratch data sent to the ISP.
     * r5 is known zero, r7 is the fixed callback table. Park the caller's
     * saved r4 and r9 there for this loop, and use the r4 slot from the
     * existing 3d7fa0 push. No additional stack use or shared storage. */
    ldr     r5, [sp]
    mov     r7, r9
    ldr     r0, =0xc146f4d8
.global live_sample
live_sample:
    ldr     r0, [r0]
    str     r0, [sp]
    mvn     r9, sp
    mov     r0, #0
    cmp     r0, #1
1:  mov     r2, r10
    mov     r1, r6
    ldr     r3, =0xc09e388c
    ldr     r3, [r3, r4, lsl #2]
    mov     r0, #0
    blx     r3
    bl      next_pass
    blt     1b
    str     r5, [sp]
    mov     r5, #0
    mov     r9, r7
    ldr     r7, =0xc09e388c
    b       finish_passes
2:  cmp     r5, #1
    b       original_passes

/* Replace only the loads of &live_gain. A shared helper called separately,
 * from a different frame or with r9 repurposed gets the stock
 * pointer. Do not dereference any stack address to identify the caller.
 * The scratch register is overwritten unconditionally on rejoining f3. */
.macro reader name, dst, scratch, depth, resume, save_r2=0
.global \name
\name:
.if \save_r2
    mov     r6, r2
.endif
    mrs     \scratch, cpsr
    add     \dst, sp, #(\depth & 0x3ff)
.if \depth > 0x3ff
    add     \dst, \dst, #0x400
.endif
    mvn     \dst, \dst
    cmp     \dst, r9
    mvneq   \dst, r9
    ldrne   \dst, =0xc146f4d8
    msr     cpsr_f, \scratch
    b       \resume
.endm

reader live_a, r3,  r2, 0x12c, return_a, 1
reader live_b, r0,  r2, 0x12c, return_b
#ifndef LIVE_RELEASE
reader live_c, r10, r2, 0x200, return_c, 1
#endif
reader live_d, r1,  r2, 0x28c, return_d
reader live_e, r0,  r5, 0x3a4, return_e
reader live_f, r1,  r0, 0x3a4, return_f
reader live_g, r0,  r5, 0x4d4, return_g
reader live_h, r1,  r0, 0x4d4, return_h
.ltorg

#ifdef LIVE_RELEASE
/* At both sites r5 is the 3d6a00 context. */
.macro live_bank tmp, fallback
    cmp     \tmp, #0
    ldreq   \tmp, [r5, #0x148]
    cmpeq   \tmp, #0
    bne     \fallback
#ifdef TNCS_V57
    ldr     \tmp, [r5, #0x44]
    tncs_mode \tmp
    bne     \fallback
#endif
    ldr     \tmp, [r5, #0x10]
    cmp     \tmp, #5
    beq     \fallback
    ldr     \tmp, =0xc1401123
    ldrb    \tmp, [\tmp]
    cmp     \tmp, #0
    bne     \fallback
.endm

.global live_c
live_c:
    /* 3e1700 reloads r2 and 3e1708 sets NZCV before any flag use. */
    mov     r6, r2
    add     r10, sp, #0x200
    mvn     r10, r10
    cmp     r10, r9
    mvneq   r10, r9
    beq     return_c

    /* Only inspect the frame for the 3e0edc callback of 3d6a00.
     * The sixth argument is unused by this callback; 3d6a30 calls
     * 3dd26c to replace both arguments before calling 3e50c0. */
    ldr     r10, =0x3e0ef0
    cmp     lr, r10
    bne     original_gain
    ldr     r2, [sp, #0x1c]
    ldr     r10, =0x3d6a30
    cmp     r2, r10
    ldreq   r2, [sp, #0x24]
    cmpeq   r2, r5
    bne     original_gain
    ldr     r2, [sp]
    live_bank r2, original_gain
    ldr     r2, =0xc146f4d8
.global release_sample
release_sample:
    ldr     r2, [r2]
    add     r10, sp, #0x24
    str     r2, [r10]
    b       return_c
original_gain:
    ldr     r10, =0xc146f4d8
    b       return_c

/* Replace just the final 41f334 + 41f104 pair in 3d6a00. Fuse the
 * original masks in order, including any high bits supplied by f3.
 * Each store publishes a complete word, not a three-word transaction. */
.global live_words
live_words:
    orr     ip, r6, r1
    live_bank ip, stock_low
.global live_publish
live_publish:
    ldr     r1, =0x30210b1c
    mov     r2, #0
    str     r2, [r1, #0x38]
    mov     r4, #3
1:  ldr     r2, [r1]
    ldmia   r0!, {r3, ip}
    lsr     r2, r2, #9
    orr     r2, r3, r2, lsl #9
    bic     r2, r2, #0xff0000
    orr     r2, r2, ip, lsl #16
    str     r2, [r1], #4
    subs    r4, r4, #1
    bne     1b
    mov     r0, #0
    b       words_done
.ltorg
#endif
