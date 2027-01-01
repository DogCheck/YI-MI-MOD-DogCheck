/* 3.2-f3 MAIN. Only the master-template consumers opt out of lens matching.
 * Never change the lens name, connection state or any lens driver entry. */
.syntax unified
.arm
.text
.balign 4
.macro is_c
    ldr     ip, =0xc09c3038
    ldr     ip, [ip]
    cmp     ip, #7
.endm

/* Four photo-page callers check presence and then the supported-name list.
 * Keep their native card, mode, current-record and bitmap checks. */
.global c_present, c_supported, c_thumbnail
c_present:
    is_c
    bne     stock_present
    mov     r0, #1
    bx      lr
c_supported:
    is_c
    moveq   r0, #1
    bxeq    lr
    push    {r4, lr}
    b       stock_supported
c_thumbnail:
    is_c
    bne     stock_match_file
    mov     r0, #1
    bx      lr

/* 16159c has allocated its frame. Keep the native JSON parser and all
 * checks starting with exposure mode at 161638. */
.global c_validate
c_validate:
    is_c
    movne   r2, #0x80
    bne     stock_validate
    mov     r6, r0
    mov     r4, #0
    b       check_exposure

/* All three aperture branches of 16180c call this shared fragment. This
 * also covers asynchronous reloads that omit the interactive validator.
 * Limits are f-number x 10 and may be reported in either order. */
.global c_aperture
c_aperture:
    mov     r7, #0
    is_c
    bne     stock_aperture
    ldr     ip, =0xc1514798
    ldr     r0, [ip, #0x18]
    cmp     r0, #0
    beq     .Lno_iris
    ldrb    r0, [ip, #-0x1b]
    cmp     r0, #0
    ldreq   r0, =0xc09b7eeb
    ldrbeq  r0, [r0]
    cmpeq   r0, #0
    beq     .Lno_iris
    ldm     ip, {r0, r1}
    cmp     r0, r1
    movhi   r2, r1
    movhi   r1, r0
    movhi   r0, r2
    cmp     r0, #10
    blo     .Lno_iris
    cmp     r1, #320
    bhi     .Lno_iris
    ldr     r6, [r5, #4]
    cmp     r6, #0
    beq     .Lno_iris
    cmp     r6, r0
    movlo   r6, r0
    cmp     r6, r1
    movhi   r6, r1
    b       aperture_args
.Lno_iris:
    /* Each caller has the same seven-instruction read/compare/write
     * block, with r7=0 meaning no update. Rejoin at its BEQ destination. */
    add     pc, lr, #0x1c

/* Prefer the native lens's default when present. Otherwise try the other
 * record. The original firmware validates '/' or '\' on the final choice. */
.global c_default
c_default:
    is_c
    bne     .Lchoose
    cmp     r0, #2
    ldrbeq  r2, [r1, #0x38]
    ldrbne  r2, [r1, #8]
    movne   r0, #1
    cmp     r2, #0x2f
    cmpne   r2, #0x5c
    rsbne   r0, r0, #3
.Lchoose:
    cmp     r0, #2
    b       stock_default

/* Zoom lookup just finished; the prime lookup follows. Stage the former
 * if available and prefer the latter unless the actual zoom matched.
 * When neither exists, do not reload an old path from a different card. */
.global c_initial
c_initial:
    is_c
    bne     .Loriginal_init
    mov     r2, #0
    strb    r2, [r4, #0x6c]
    cmp     r1, #0
    moveq   r7, #1
    cmp     r7, #2
    movne   r7, #1
    b       initial_zoom
.Loriginal_init:
    cmp     r7, #2
    b       stock_initial

/* The path is already valid here. Keep an explicit user selection across
 * lens changes in C, even if its JSON still names the original lens. */
.global c_keep
c_keep:
    beq     keep_selection
    is_c
    beq     keep_selection
    b       stock_reselect

/* No default means no fast-path match. Do not compare against address 4. */
.global c_compare
c_compare:
    cmp     r0, #0
    addne   r1, r0, #4
    bne     compare_paths
    mov     r1, #0
    ldr     r0, [r6, #8]
    b       apply_selection
    .ltorg
