/* 3.2-f3. Keep the factory thumbnail and main JPEG. The shared writer
 * also handles normal photos, so identify the actual panorama call chain
 * instead of relying on the dial still being in the same position. */
.syntax unified
.arm
.text
.balign 4
.global pano_pack, pano_preview
pano_pack:
    ldr     r2, [sp, #0x104]    /* f9ec0: 0xdc locals + 10 saved words */
    ldr     ip, =0xfa510
    cmp     r2, ip
    bne     pack_native
    ldr     r2, [sp, #0x130]    /* fa3cc: 0xc locals + 8 words */
    ldr     ip, =0xa0930
    cmp     r2, ip
    bne     pack_native
    ldr     r2, [sp, #0x378]    /* a0854: 0x234 locals + saved r4-r6,ip,lr */
    ldr     ip, =0xa1c40
    cmp     r2, ip
    ldreq   r2, [r1]
    cmpeq   r2, #4
    moveq   r2, #0
    streq   r2, [r1, #0x3c]     /* single MP entry; 90adc also skips its metadata */
    b       pack_native

/* Old files may still have a 4:3 secondary. Only filter the v149 fast
 * loader's dimension query, not the main decoder or any other caller.
 * The module installs its own code at 793b4 after the firmware boots. */
pano_preview:
    ldr     ip, =0x7946c
    cmp     lr, ip
    ldreq   ip, =0xc1403e38
    cmpeq   r6, ip
    bne     .Lscan
    push    {r4, lr}
    bl      .Lscan
    ldr     r1, [sp, #24]       /* loader's saved main width and height */
    ldr     r2, [sp, #28]
    cmp     r1, #5184
    cmpls   r2, #5184
    bhi     .Lfull
    lsl     r3, r0, #16
    lsr     r3, r3, #16
    lsr     ip, r0, #16
    cmp     r3, #0
    cmpne   ip, #0
    beq     .Lfull
    cmp     r3, #1920
    cmpls   ip, #1440
    cmpls   r3, r1
    cmpls   ip, r2
    bhi     .Lfull
    mul     r4, r3, r2
    mul     r3, ip, r1
    cmp     r3, r4
    popeq   {r4, pc}
.Lfull:
    mvn     r0, #0              /* normal no-preview return: decode main */
    pop     {r4, pc}
.Lscan:
    push    {r4, lr}            /* displaced prologue at 2832e4 */
    b       scan_native
    .ltorg
