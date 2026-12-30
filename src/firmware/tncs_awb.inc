/* R/G and B/G in Q10, Duv in Q8, solver and IIR history in Q9. No task stack.
 * Only a matching destination may consume a pending result. Never spin if
 * another task is in the solver or fall back to an old pair on a bad frame. */
#ifndef TNCS_AWB59
.global awb_zero_begin, awb_solve, awb_output, awb_zero_end
awb_zero_begin:
awb_solve:
#endif
    ldr r2, =state
    mov r3, #1
    swp ip, r3, [r2]
    cmp ip, #0
    bne stock_stats
    add r3, r2, #SAVED
    stmia r3, {r0,r1,r4-r11,lr}
    mov r11, r2
#ifdef TNCS_AWB59
    wb_choose
#else
    mov r3, #0
    str r3, [r11,#DEST]
    str r3, [r11,#SHOT_PAIR]
    automatic r3, reject
#endif
    ldr r3, =0xc14b0424
    cmp r0, r3
    bne reject
    ldr r7, [r0,#16]
    ldr r8, [r0,#20]
#ifdef TNCS_AWB59
    /* 3.2 has room for only 256 cells before its next stats field. */
    sub r1, r7, #4
    sub r2, r8, #4
    cmp r1, #12
    cmpls r2, #12
#else
    sub r1, r7, #1
    sub r2, r8, #1
    cmp r1, #15
    cmpls r2, #15
#endif
    bhi reject
    mul r1, r7, r8
    ldr r2, [r0,#12]
    cmp r1, r2
    bne reject
    add r4, r0, #40
    mov r2, r4
    mov r3, #0
1:  ldrh r0, [r2,#2]
    cmp r0, #3600
    movhs r0, #0
    cmp r0, r3
    movhi r3, r0
    add r2, r2, #44
    subs r1, r1, #1
    bne 1b
    cmp r3, #80
    blo reject
    str r3, [r11,#MAXG]
    mov r3, r3, lsr #3
    cmp r3, #40
    movlo r3, #40
    str r3, [r11,#MING]
    str r1, [r11,#VALID]
    str r1, [r11,#SUMW]
    str r1, [r11,#SUMCORE]
    str r1, [r11,#SUMR]
    str r1, [r11,#SUMB]
    sub r7, r7, #1
    sub r8, r8, #1
    mov r6, #0
row:
    mov r5, #0
block:
    cmp r5, #0
    cmpne r5, r7
    bne 1f
    cmp r6, #0
    cmpne r6, r8
    beq next
1:  ldrh r9, [r4,#2]
    ldr r3, [r11,#MING]
    cmp r9, r3
    blo next
    ldrh r0, [r4]
    ldrh r10, [r4,#8]
    cmp r0, #15
    cmphs r10, #15
    blo next
    ldr r2, =3500
    cmp r9, r2
    cmpls r0, r2
    cmpls r10, r2
    bhi next
    mov r0, r0, lsl #10
    mov r1, r9
    bl quotient
    ldr r1, =358
    sub r1, r0, r1
    cmp r1, #564
    bhi next
    str r0, [r11,#RG]
    mov r0, r10, lsl #10
    mov r1, r9
    bl quotient
    sub r1, r0, #246
    cmp r1, #624
    bhi next
    str r0, [r11,#BG]
    ldr r0, [r11,#RG]
    bl locus
    mov r1, r0
    ldr r0, [r11,#BG]
    mov r0, r0, lsl #8
    bl quotient
    ldr r1, =287
    cmp r0, r1
    bhi next
    ldr r1, [r11,#RG]
    subs r1, r1, #532
    movlo r1, #0
    mov r2, #205
    mul r3, r1, r2
    mov r1, #184
    add r1, r1, r3, lsr #10
    cmp r1, #220
    movhi r1, #220
    cmp r0, r1
    blo next
    mov r3, #0
    str r3, [r11,#CORE]
    cmp r0, #220
    blo below
    cmp r0, #268
    bhi above
    mov r10, #16
    str r10, [r11,#CORE]
    b weight
below:
    sub r0, r0, r1
    add r0, r0, r0, lsl #2
    mov r0, r0, lsl #1
    rsb r1, r1, #220
    bl quotient
    add r10, r0, #6
    b weight
above:
    ldr r1, =287
    sub r0, r1, r0
    add r0, r0, r0, lsl #1
    mov r0, r0, lsl #2
    mov r1, #19
    bl quotient
    add r10, r0, #4
weight:
    mov r0, r9, lsl #6
    ldr r1, [r11,#MAXG]
    bl quotient
    cmp r0, #64
    movhi r0, #64
    mul r1, r0, r0
    mul r2, r0, r1
    movs r2, r2, lsr #12
    moveq r2, #1
    mul r3, r2, r10
    mov r10, r3
    /* A missing right/bottom neighbour contributes zero gradient. */
    cmp r5, r7
    moveq r0, r9
    ldrhne r0, [r4,#46]
    subs r0, r0, r9
    rsbmi r0, r0, #0
    add r1, r7, #1
    mov r2, #44
    mla r3, r1, r2, r4
    cmp r6, r8
    moveq r1, r9
    ldrhne r1, [r3,#2]
    subs r1, r1, r9
    rsbmi r1, r1, #0
    add r0, r0, r1
    mov r0, r0, lsl #4
    mov r1, r9
    bl quotient
    cmp r0, #15
    movhi r0, #15
    add r0, r0, #5
    mul r1, r0, r10
    mov r1, r1, lsr #6
    cmp r5, #0
    cmpne r5, r7
    cmpne r6, #0
    cmpne r6, r8
#ifdef TNCS_AWB59
    moveq r1, r1, lsr #1
    cmp r1, #1
    movlo r1, #1
#else
    bne 2f
    movs r1, r1, lsr #1
    moveq r1, #1
#endif
2:  ldr r0, [r11,#CORE]
    cmp r0, #0
    ldrne r0, [r11,#SUMCORE]
    addne r0, r0, r1
    strne r0, [r11,#SUMCORE]
    ldr r0, [r11,#SUMW]
    add r0, r0, r1
    str r0, [r11,#SUMW]
    ldr r0, [r11,#VALID]
    add r0, r0, #1
    str r0, [r11,#VALID]
    ldr r2, [r11,#RG]
    ldr r3, [r11,#SUMR]
    mla r0, r1, r2, r3
    str r0, [r11,#SUMR]
    ldr r2, [r11,#BG]
    ldr r3, [r11,#SUMB]
    mla r0, r1, r2, r3
    str r0, [r11,#SUMB]
next:
    add r4, r4, #44
    add r5, r5, #1
    cmp r5, r7
    bls block
    add r6, r6, #1
    cmp r6, r8
    bls row
    ldr r5, [r11,#VALID]
    ldr r6, [r11,#SUMW]
    cmp r5, #4
    cmphs r6, #16
    blo reject
    ldr r0, [r11,#SUMR]
    mov r1, r6
    bl quotient
    mov r4, r0
    bl locus
    mov r7, r0
    ldr r0, [r11,#SUMB]
    mov r1, r6
    bl quotient
#ifdef TNCS_AWB59
    /* Clamp B/G itself before calculating warm-light Duv (spec section 4).
       Do not quantize a non-warm estimate via an extra Q8 round trip. */
    ldr r1, [r11,#SUMCORE]
    mov r2, #195
    cmp r5, #12
    bhs 1f
    cmp r6, r1, lsl #3
    movhi r2, #230
1:  ldr r3, =271
    mul r1, r7, r2
    cmp r0, r1, lsr #8
    movlo r0, r1, lsr #8
    mul r1, r7, r3
    cmp r0, r1, lsr #8
    movhi r0, r1, lsr #8
    mov r1, r0
    ldr r3, =558
    cmp r4, r3
    bls 3f
    sub r4, r4, r3
    add r4, r4, r4, lsl #1
    add r4, r3, r4, lsr #2
    mov r0, r0, lsl #8
    mov r1, r7
    bl quotient
#else
    mov r0, r0, lsl #8
    mov r1, r7
    bl quotient
    ldr r1, [r11,#SUMCORE]
    cmp r5, #12
    mov r2, #195
    bhs 1f
    cmp r6, r1, lsl #3
    movhi r2, #230
1:  ldr r3, =271
    ldr r1, =558
    cmp r4, r1
    bls 2f
    sub r4, r4, r1
    add r4, r4, r4, lsl #1
    add r4, r1, r4, lsr #2
#endif
    mov r2, #241
    ldr r3, =266
2:  cmp r0, r2
    movlo r0, r2
    cmp r0, r3
    movhi r0, r3
    mov r5, r0
    mov r0, r4
    bl locus
    mul r1, r0, r5
    mov r1, r1, lsr #8
3:  mov r0, #524288
    bl quotient
    mov r5, r0
    mov r1, r4
    mov r0, #524288
    bl quotient
    mov r4, r0
    ldr r1, =450
    ldr r2, =2200
    cmp r4, r1
    movlo r4, r1
    cmp r5, r1
    movlo r5, r1
    cmp r4, r2
    movhi r4, r2
    cmp r5, r2
    movhi r5, r2
    ldr r0, [r11,#PAIR]
    cmp r0, #0
    beq publish
    mov r1, r0, lsl #16
    mov r1, r1, lsr #16
    mov r2, r0, lsr #16
    subs r3, r4, r1
    rsbmi r3, r3, #0
    subs r0, r5, r2
    rsbmi r0, r0, #0
    add r3, r0, r3
    cmp r3, #96
    addls r1, r1, r1, lsl #1
    addls r2, r2, r2, lsl #1
    movls r0, #2
    movhi r0, #1
    add r4, r4, r1
    add r5, r5, r2
    add r4, r4, r0
    add r5, r5, r0
    mov r4, r4, lsr r0
    mov r5, r5, lsr r0
publish:
#ifdef TNCS_AWB59
    wb_remember
#endif
    orr r4, r4, r5, lsl #16
    str r4, [r11,#PENDING]
    ldr r2, [r11,#SAVED+16]  /* saved r6 is the result pointer */
    str r2, [r11,#DEST]
    b release
reject:
#ifndef TNCS_AWB59
    mov r3, #0
    str r3, [r11,#PAIR]
#endif
release:
    mov r2, r11
    add r3, r11, #SAVED
    ldmia r3, {r0,r1,r4-r11,lr}
    mov r3, #0
    str r3, [r2,#LOCK]
    b stock_stats

#ifndef TNCS_AWB59
/* Same-task WB result copy: {R,Gr,Gb,B}. Preserve stock greens and keep
   the 3.2 DNG metadata in step without editing the DNG tag after the fact. */
awb_output:
    cmp r2, #16
    bne stock_copy
    ldr ip, =state
    mov r3, #1
    swp r2, r3, [ip]
    cmp r2, #0
    movne r2, #16
    bne stock_copy
    ldr r3, [ip,#DEST]
    cmp r3, r0
    bne fallback
    str r2, [ip,#DEST]
    automatic r3, reset
    ldr r3, [ip,#PENDING]
    str r3, [ip,#PAIR]
#ifdef TNCS_V57
    /* 3.2 AsShotNeutral (b8ec0..b8ee4) uses 256/R, 512/G, 256/B.
       Round R and B once here; matrix, JPEG and DNG use this same pair.
       Never scale the factory fallback or feed Q8 back into the Q9 IIR. */
    add r3, r3, #0x10000
    add r3, r3, #1
    bic r3, r3, #0x10000  /* B bit 0 must not shift into R bit 15 */
    mov r3, r3, lsr #1
#endif
    str r3, [ip,#SHOT_PAIR]
    mov r2, r3, lsl #16
    mov r2, r2, lsr #16
    mov r3, r3, lsr #16
    str r2, [r0]
    str r3, [r0,#12]
    ldr r2, [r1,#4]
    ldr r3, [r1,#8]
    str r2, [r0,#4]
    str r3, [r0,#8]
    mov r2, #0
    str r2, [ip,#LOCK]
    bx lr
reset:
    str r2, [ip,#PAIR]
fallback:
    str r2, [ip,#LOCK]
    mov r2, #16
    b stock_copy

/* rg is in [358,922]. Linear interpolation in Q10, 32 samples per bin. */
locus:
    sub r0, r0, #352
    mov r1, r0, lsr #5
    and r0, r0, #31
    ldr r2, =planck
    add r2, r2, r1, lsl #2
    ldmia r2, {r1,r3}
    sub r3, r3, r1
    mov r1, r1, lsl #5
    mla r2, r0, r3, r1
    mov r0, r2, lsr #5
    bx lr

/* Unsigned floor(r0 / r1); denominators are bounded away from zero. */
quotient:
    cmp r0, r1
    movlo r0, #0
    bxlo lr
    clz r2, r1
    clz r3, r0
    sub r2, r2, r3
    mov r1, r1, lsl r2
    mov r3, #0
1:  cmp r0, r1
    subhs r0, r0, r1
    adc r3, r3, r3
    mov r1, r1, lsr #1
    subs r2, r2, #1
    bpl 1b
    mov r0, r3
    bx lr
awb_zero_end:
#endif
    .ltorg
