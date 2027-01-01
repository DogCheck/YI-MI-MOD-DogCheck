/* 3.2-f3, inside the primary encoder setup at 0x410f34. The field names
 * are inferred from the native low-rate presets, not a hardware spec. */
.syntax unified
.arm
.text
.balign 4
.global video_rc
video_rc:
    ldr     r1, [r7]
    cmp     r1, #0
    cmpeq   r3, #0              /* native +0x6c mode */
    cmpeq   r0, #21
    cmpeq   sl, #16
    cmpeq   fp, #32
    bne     .Lnative
    ldr     r1, =0xc14010b8
    ldr     r1, [r1]
    cmp     r1, #1
    ldr     r1, =0xc14e11c4
    ldrb    r1, [r1]
    cmpeq   r1, #0
    bne     .Lnative

    /* 0x410d54 saved the caller's r4 (encoder parameters) and return PC.
     * Gate on what reached the driver, not the menu or the card estimate.
     * In particular a low-rate M1PLUS override must stay completely native. */
    ldr     r1, [sp, #24]
    ldr     r2, =0x410174
    cmp     r1, r2
    bne     .Lnative
    ldr     ip, [sp]
    ldr     r1, [ip, #8]
    ldr     r2, [r7, #0x1c]
    cmp     r1, r2
    bne     .Lnative
    ldr     r2, [ip]
    ldr     r3, [ip, #4]
    cmp     r2, r3
    bne     .Lnative
    ldr     ip, [ip, #0x10]
    ldr     r3, =0x04380780
    cmp     ip, r3
    bne     .Luhd
    ldr     r3, =5994
    cmp     r2, r3
    ldreq   r3, =60000
    beq     .Lfhd
    ldr     r3, =2997
    cmp     r2, r3
    ldrne   r3, =2397
    cmpne   r2, r3
    bne     .Lnative
    ldr     r3, =30000
.Lfhd:
    cmp     r1, r3
    bne     .Lnative
    mov     r0, #17
    mov     sl, #12
    b       .Lmirror
.Luhd:
    cmp     ip, r3, lsl #1      /* 3840 x 2160 */
    ldr     r3, =2997
    cmpeq   r2, r3
    ldr     r3, =100000
    cmpeq   r1, r3
    bne     .Lnative
    mov     r0, #19
    mov     sl, #14
.Lmirror:
    /* Keep the firmware's shadow in step. The native code packs both
     * registers and the duplicate field in 0x300c02f4, preserving crop. */
    str     sl, [r7, #0x24]
    str     r0, [r7, #0x2c]
.Lnative:
    ldr     r1, [r7]
    b       rc_resume
    .ltorg
