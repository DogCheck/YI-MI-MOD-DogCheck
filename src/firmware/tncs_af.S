/* 3.2-f3 MAIN: the temporary focus and return passes share ISP bank 0.
 * Keep their native kind, sensor calls, statistics and frame scheduling. */
.syntax unified
.arm
.text
.balign 4
.global af_enter, af_return, af_words, af_nr
af_enter:
    mov     r5, #0x15
    b       select_pass
af_return:
    mov     r5, #0x16
select_pass:
    /* 3d8d9c has saved {r4,r5,lr}; 3d8e34 just built the context in r4. */
    ldr     r0, =0xc1401116
    ldrb    r1, [r0]
    ldrb    r0, [r0,#13]       /* 0xc1401123: movie */
    orrs    r0, r0, r1
    bne     fallback
    ldr     r0, [r4,#0x10]
    sub     r0, r0, #1
    cmp     r0, #3             /* M, P, A, S */
    bhi     fallback
    ldr     r0, [r4,#0x44]
    cmp     r0, #0
    beq     photo_af
    sub     r0, r0, #0x27
    cmp     r0, #9
    bhi     fallback
photo_af:
    mov     r0, r5
    bl      select_bank
    cmp     r0, #0
    bne     fallback
    bl      set_bank           /* r1 = ctx; ctx->bank = 0 */
    mov     r0, r5
    cmp     r0, #0x15
    ldreq   r4, =0xc1469804    /* camera context + 0x170: AF gain */
    ldrne   r4, =0xc146f4d8    /* current monitor gain on return */
.global af_sample
af_sample:
    ldr     r4, [r4]
    /* 3d7fa0 saves r4 first in its 24-byte frame. Use the same inverted
     * frame address as V57 live_c. Never swap the global AE word, even for
     * the duration of the call: a concurrent update must survive return. */
    mov     r5, r9
    sub     r9, sp, #24
    mvn     r9, r9
    bl      isp_config
    mov     r9, r5
    pop     {r4,r5,pc}
fallback:
    cmp     r5, #0x15
    ldreq   r0, =0xc146f4d8
    beq     enter_original
    mov     r0, #0x16
    b       return_original

/* Match only this invocation, not other callers of these shared helpers.
 * 3d6b28 uses 0x198 bytes; its 3d6a00 callee another 0x48. */
.macro af_frame depth, other
    sub     ip, r6, #0x15
    cmp     ip, #1
    bhi     \other
    add     ip, sp, #\depth
    mvn     ip, ip
    cmp     ip, r9
    bne     \other
.endm
af_words:
    add     r0, sp, #0x14
    cmp     r1, #0
    bne     words_original
    af_frame 0x1e0, words_original
    b       live_publish       /* V57: one complete store per word */
af_nr:
    af_frame 0x198, 1f
    /* The vendor provider has already filled sp+8. Do not select the
     * still-image TNCS noise profile by ctx+0x70 for these two passes. */
    mov     r0, r6
    add     r1, sp, #8
    mov     r2, r5
    bl      stock_nr
    b       nr_done
1:  mov     ip, #8
    b       nr_original
.ltorg
