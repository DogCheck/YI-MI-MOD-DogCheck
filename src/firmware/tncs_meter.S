/* 3.2-f3 MAIN, 374ad4. The native loop has already bounded r2 by r0.
 * Skip zero runs in the 81x81 map, but always use the original additions,
 * overflow flag and row advance. No shared cache or task stack. */
.syntax unified
.arm
.text
.balign 4
.global meter_sparse
meter_sparse:
    cmp     r0, #81
    cmpeq   r11, #81
    bne     meter_bit
1:  mov     r5, r2, lsr #5
    ldr     r5, [r10, r5, lsl #2]
    and     r6, r2, #31
    movs    r5, r5, lsr r6
    beq     2f
    tst     r5, #1
    bne     meter_hit
    /* ARMv5: isolate the lowest set bit, then count its trailing zeros. */
    rsb     r6, r5, #0
    and     r5, r5, r6
    clz     r5, r5
    add     r2, r2, #31
    sub     r2, r2, r5
    cmp     r2, r0
    blo     meter_hit
    b       3f
2:  bic     r2, r2, #31
    add     r2, r2, #32
    cmp     r2, r0
    blo     1b
    /* Replay the last miss for identical scratch registers at row exit. */
3:  sub     r2, r0, #1
    b       meter_bit
