/* 3.2-f3 MAIN, 28fcbc: the ordinary photo monitor, not the still job.
 * r4 is the descriptor. Only the measured channel and three-slot layout
 * are covered. The factory paths handle all other descriptors. */
.arm
.text
.balign 4
.macro photo_raw tmp, fallback
    cmp     r6, #0
    ldreq   \tmp, =0x30180044
    cmpeq   r5, \tmp
    ldreq   \tmp, [r4]
    subeq   \tmp, \tmp, #0x200
    cmpeq   \tmp, #1
    ldreq   \tmp, [r4, #4]
    cmpeq   \tmp, #10
    ldreq   \tmp, [r4, #8]
    cmpeq   \tmp, #0
    ldreq   \tmp, [r4, #0x54]
    cmpeq   \tmp, #0
    ldreq   \tmp, [r4, #0xa8]
    subeq   \tmp, \tmp, #0x03000000
    cmpeq   \tmp, #11
    ldreq   \tmp, [r4, #0x9c]
    cmpeq   \tmp, #720
    ldreq   \tmp, [r4, #0xa4]
    cmpeq   \tmp, #480
    ldreq   \tmp, [r4, #0xb0]
    cmpeq   \tmp, #1744
    ldreq   \tmp, [r4, #0xb8]
    cmpeq   \tmp, #788
    ldreq   \tmp, =0xc1401123
    ldrbeq  \tmp, [\tmp]
    cmpeq   \tmp, #0
    bne     \fallback
.endm

.global live_raw_tail
live_raw_tail:
    /* Word 3 of this three-entry list belongs to YUV. Substitute the
     * last valid RAW slot in the local copy only, never in the list. */
    push    {r3, ip}
    mrs     ip, cpsr
    ldr     r3, =0xc145ce1c
    cmp     r0, r3
    ldr     r0, [r0, #12]
    ldreq   r3, =0x00d68400
    cmpeq   r0, r3
    ldreq   r3, =0x015fb8c0
    cmpeq   r2, r3
    bne     1f
    photo_raw r3, 1f
    mov     r0, r2
1:  msr     cpsr_f, ip
    pop     {r3, ip}
    b       raw_tail_done

.global live_raw_ring
live_raw_ring:
    /* 29068c cleared r2. Keep the original channel comparison flags and
     * let 2906c8 publish the bounded index and limit in a single store. */
    photo_raw r0, 2f
    ldr     r0, [r4, #0xac]
    ldr     r2, =0xc145ce1c
    cmp     r0, r2
    mov     r2, #0
    bne     2f
    cmp     r1, #0x200
    movhi   r1, #0
    ldr     r0, [r5, #0x1e4]
    bic     r0, r0, #0xf00
    bic     r0, r0, #7
    orr     r0, r0, r1
    mov     r1, #2
    orr     r0, r0, r1
    cmp     r6, #1
    b       raw_ring_store
2:  cmp     r6, #1
    ldr     r0, [r5, #0x1e4]
    b       raw_ring_orig
.ltorg
