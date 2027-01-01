/* V61 3.2-f3. Reuse the spent S2 tag, never the live ISP or extra RAM.
 * The solver saved r4-r11 and lr before calling either helper. */
.equ DRIVE, 0xc1401133
.equ BRACKET, 0xc143449c
.global wb_frame
wb_invalidate:
    str r1, [ip,#SNAP]
    str r1, [ip,#SNAP_TAG]
    b wb_lock

/* 36e97c stores a halfword, with unrelated data in the upper half.
 * UI drive property 2 also represents bracketing; never pin that path. */
.macro burst_tag ctx, other
    ldrh r7, [\ctx,#0x50]
    cmp r7, #0
    beq \other
    ldr ip, =DRIVE
    ldrb ip, [ip]
    sub r10, ip, #1
    cmp r10, #1
    bhi \other
    ldr r10, =BRACKET
    ldrb r10, [r10]
    cmp r10, #0
    bne \other
    eor ip, r1, ip, lsl #30
    orr ip, ip, r7, lsl #8
.endm

wb_history:
    ldr r3, [r11,#IIR_TAG]
    burst_tag r5, .Lnormal
    cmp r7, #1
    beq .Lfirst
    cmp r1, r3
    cmpeq r9, #0                 /* no unconsumed destination */
    cmpeq r8, #0                 /* a fresh S2 always wins */
    ldreq r4, [r11,#SNAP_TAG]
    sub ip, ip, #0x100
    cmpeq ip, r4
    bne .Lfirst
    ldr r4, [r11,#PAIR]          /* only awb_output commits the Q9 pair */
    cmp r4, #0
    beq .Lfirst
    mov r5, r4, lsr #16
    mov r4, r4, lsl #16
    mov r4, r4, lsr #16
    b publish
.Lfirst:
    mov r3, #0                   /* no IIR across groups or lost frames */
.Lnormal:
    bx lr

wb_commit:
    str r2, [r11,#IIR_TIME]
    ldr r6, [r11,#SAVED+12]      /* original r5, not a solved blue gain */
    burst_tag r6, .Lsingle
    str ip, [r11,#SNAP_TAG]
    bx lr
.Lsingle:
    mov ip, #0
    str ip, [r11,#SNAP_TAG]
    bx lr

/* 11ffcc: r1 = r6+144h, the current queued frame, not the solver's most
 * recent frame. 120040 loads its four WB words from r6+2c0h AFTER ISP
 * setup. Supply the matching native pair to V57's one-shot matrix reader
 * even when the solver has already finished and the shutter is released. */
wb_frame:
    ldrh ip, [r1,#0x38]
    cmp ip, #0
    beq still_setup
    ldr ip, [r1,#0x3c]
    cmp ip, #0
    bne still_setup
    ldr ip, =BRACKET
    ldrb ip, [ip]
    cmp ip, #0
    bne still_setup
    ldr ip, =DRIVE
    ldrb ip, [ip]
    sub r2, ip, #1
    cmp r2, #1
    bhi still_setup
    ldr r2, [r1,#0x44]
    orr r2, r2, #0x5a000000
    eor r2, r2, ip, lsl #30
    ldr ip, =state
    ldr r3, [ip,#SNAP_TAG]
    bic r3, r3, #0xff00
    bic r3, r3, #0xff0000
    cmp r2, r3
    bne still_setup
    ldr r2, [r6,#0x2c0]
    ldr r3, [r6,#0x2cc]
    sub r2, r2, #225
    sub r3, r3, #225
    ldr ip, =875
    cmp r2, ip
    cmpls r3, ip
    bhi still_setup
    add r2, r2, #225
    add r3, r3, #225
    orr r2, r2, r3, lsl #16
    ldr ip, =state
    str r2, [ip,#SHOT_PAIR]
    b still_setup
    .ltorg
