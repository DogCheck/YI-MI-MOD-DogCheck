/* V61, 3.2-f3. Only call sites outside the update/rescue set are changed.
 * Leave the shared 15000 kbps path (also used by 720p60) untouched. */
.syntax unified
.arm
.text
.balign 4
.global fhd_kbps, fhd_seconds, fhd_card_seconds

/* r0 = format. Preserve r0-r2; return ip = override or 0, r3 = FPS ID.
 * Match complete menu tuples so hidden modes and transitions fall through. */
.Lprofile:
    ldr     ip, =0xc14e11c4      /* special recording, as in 0xee0a4 */
    ldrb    ip, [ip]
    cmp     ip, #0
    bne     .Lother
    ldr     ip, =0xc140116c
    ldr     r3, [ip, #8]
    ldrb    ip, [ip, #0x31]
#ifdef TNCS_UHD_OFFSET
    cmp     r0, #0x50
    bne     uhd_profile
#endif
    cmp     r3, #2
    cmpeq   ip, #6              /* 59.94 */
    ldreq   ip, =60000
    bxeq    lr
    cmp     r3, #1
    cmpeq   ip, #7              /* 29.97 */
    beq     .Lslow
    cmp     r3, #3
    cmpeq   ip, #8              /* 23.97 */
    bne     .Lother
.Lslow:
    ldr     ip, =30000
    bx      lr
.Lother:
    mov     ip, #0
    bx      lr

/* 0x11b1c4: used for both MP4 setup and the recording descriptor. */
fhd_kbps:
#ifndef TNCS_UHD_OFFSET
    cmp     r0, #0x50
    bne     stock_kbps
#endif
    push    {r4, lr}
    bl      .Lprofile
    pop     {r4, lr}
    cmp     ip, #0
    beq     stock_kbps
    mov     r0, ip
    bx      lr

/* 0x7fbbc shares its caller with still-photo capacity. */
fhd_card_seconds:
    ldr     ip, =0xc1401074
    ldr     ip, [ip, #0x44]
    cmp     ip, #1
    bne     stock_card

/* 0x86150 / 0x8753c: preserve the native reserve, allocation rounding,
 * audio overhead and time limits. Never scale a rounded seconds value. */
fhd_seconds:
#ifndef TNCS_UHD_OFFSET
    cmp     r0, #0x50
    bne     stock_seconds
#endif
    push    {r4-r9, fp, lr}     /* match 0x85fc0 */
    bl      .Lprofile
    cmp     ip, #0
    popeq   {r4-r9, fp, lr}
    beq     stock_seconds
    sub     sp, sp, #0x10
    mov     r6, r1              /* free space, KiB */
    mov     r7, r2
    bl      .Lbytes
    b       seconds_tail

/* Build the same 19-word size request as 0x11b5bc for ordinary recording.
 * Rejoin after its rate query with the same frame consumed by 0x43e30. */
.Lbytes:
    push    {r4-r7, sl, fp, lr}
    sub     sp, sp, #0x4c
    mov     fp, ip
    mov     r7, r3
    mov     r6, r0
    mov     r4, #0              /* AAC */
    mov     r5, #1              /* one second */
    mov     r0, sp
    mov     r1, #19
    bl      zero_words
    ldr     r0, =0x04380780
#ifdef TNCS_UHD_OFFSET
    cmp     r6, #0xc3
    lsleq   r0, r0, #1          /* 1920x1080 -> 3840x2160, packed u16s */
#endif
    str     r0, [sp, #4]
    ldr     r0, =0xc14c76c5
    ldrb    sl, [r0]
    cmp     sl, #1
    moveq   sl, #0
    movne   sl, #1
    str     sl, [sp, #0x10]
    mov     r0, fp
    b       bytes_tail
    .ltorg

#ifdef TNCS_UHD_OFFSET
/* Keep the burst, metering and C template slots at their original VAs. */
    .org TNCS_UHD_OFFSET
    .global uhd_profile
uhd_profile:
    cmp     r0, #0xc3
    cmpeq   r3, #1              /* 29.97 */
    cmpeq   ip, #1              /* regular 4K30 menu preset */
    ldreq   ip, =100000
    movne   ip, #0
    bx      lr
    .ltorg
#endif
