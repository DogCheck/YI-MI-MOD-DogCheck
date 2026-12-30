/* Stock 3.2-cn uses Portrait; f3 shares TNCS across the film slots.
 * IPL loads the read-only tables. Use the same 0xC... pointer form as stock;
 * no CPU writes to the gamma table between boot and DMA submission.
 * The BSS block is part of the unused main-CPU driver copy, not ISP memory. */
.syntax unified
.arm
.text
.balign 4
.equ LOCK, 0
.equ PAIR, 4
.equ DEST, 8
.equ PHOTO, 12
.equ SAVED, 16
.equ MAXG, 60
.equ MING, 64
.equ RG, 68
.equ BG, 72
.equ CORE, 76
.equ VALID, 80
.equ SUMW, 84
.equ SUMR, 88
.equ SUMB, 92
.equ SUMCORE, 96
.equ PENDING, 100
.equ SHOT_PAIR, 104

.macro tncs_mode reg
#ifdef TNCS_F3
    cmp \reg, #0
    beq .Lmode_done\@
    cmp \reg, #0x27
    blo .Lmode_done\@
    cmp \reg, #0x30
    cmpls \reg, \reg
.Lmode_done\@:
#else
    cmp \reg, #0x27
#endif
.endm

.macro tncs_ctx ctx, tmp
    ldr \tmp, [\ctx,#0x44]
    tncs_mode \tmp
#ifdef TNCS_F3
    bne .Lctx_done\@
    ldr \tmp, [\ctx,#0x10]
    cmp \tmp, #5
    movne \tmp, #0
    cmp \tmp, #0
.Lctx_done\@:
#endif
.endm

.macro portrait other
    tncs_ctx r2, ip
    bne \other
.endm

.global isp_zero_begin, sat, green, gamma_load, csup1, csup2, apsup, ycmat
.global fast_csup1, fast_csup2
.global black, matrix1, matrix2, isp_zero_end
isp_zero_begin:
sat:
    /* 370cf8 has already returned for kind != 1. Keep this shot's mode
       and gain together even if live view resumes before DNG encoding. */
    ldr ip, =state
    tncs_ctx r2, r3
    moveq r3, r1
    orreq r3, r3, #0x80000000
    movne r3, #0
    str r3, [ip,#PHOTO]
    ldreq r1, =csat
    beq copy_sat
    ldr r2, =0x298c
    b stock_sat

green:
#ifdef TNCS_F3
    ldr r2, [sp,#20]
    tncs_ctx r2, ip
#else
    cmp r8, #0x27
#endif
    beq skip_green
    b stock_green

gamma_load:
#ifdef TNCS_F3
    cmp r4, #1
    bhi 1f
    tncs_ctx r5, ip
    ldreq r0, =gamma_dma
1:  str r0, [sp,#0x20]
    b gamma_end
#else
    ldr ip, [r5,#0x44]
    /* The -2 (off) path never comes here; preserve unknown selectors. */
    cmp r4, #1
    bhi 1f
    cmp ip, #0x27
    ldreq r0, =gamma_dma
    beq gamma_end
1:  ldr r0, [r1,r4,lsl #2]
    b gamma_end
#endif

/* With the fast-provider bits set the two normal callbacks never run.
   Keep the original single writer, its channel and its return address. */
.macro fast_guard stock
    cmp r5, #0x17
    beq \stock
    cmp r1, #1
#ifdef TNCS_F3
    bne \stock
    tncs_ctx r4, ip
#else
    ldreq ip, [r4,#0x44]
    cmpeq ip, #0x27
#endif
    bne \stock
.endm
fast_csup1:
    fast_guard stock_fast1
    ldr ip, [r4,#0x70]
    cmp ip, #3200
    blo stock_fast1
    mov r1, r0
    cmp ip, #6400
    ldrlo r0, =low1
    ldrhs r0, =low2
    b write_low
fast_csup2:
    fast_guard stock_fast2
    mov r1, r0
    ldr r0, =high
    b write_high

csup1:
    tncs_ctx r2, ip
    bxne lr
    ldr r0, [r2,#0x70]
    cmp r0, #3200
    bxlo lr
    cmp r0, #6400
    ldrlo ip, =low1
    ldrhs ip, =low2
    b copy6
csup2:
    tncs_ctx r2, ip
    bxne lr
    ldr ip, =high
copy6:
    ldmia ip!, {r0,r2,r3}
    stmia r1!, {r0,r2,r3}
    ldmia ip, {r0,r2,r3}
    stmia r1, {r0,r2,r3}
    bx lr

apsup:
    portrait stock_sharp
    mov r0, #1
    str r0, [r1,#8]
    str r0, [r1,#0x40]
    mov r0, #80
    str r0, [r1,#0xc4]
    mov r0, #15
    str r0, [r1,#0xe4]
    mvn r0, #19
    str r0, [r1,#0xe8]
    mov r0, #2
    str r0, [r1,#0xec]
    ldr r3, [r2,#0x70]
    cmp r3, #800
    movlo r0, #16
    movlo ip, #80
    movhs r0, #11
    movhs ip, #64
    cmp r3, #3200
    movhs r0, #8
    movhs ip, #48
    str r0, [r1,#4]
    str ip, [r1,#0x28]
    rsb ip, ip, #0
    str ip, [r1,#0x24]
    bx lr

ycmat:
    portrait stock_yc
    ldr r3, [r2,#0x70]
    ldr ip, =yc
    cmp r3, #400
    addhi ip, ip, #16
    cmp r3, #800
    addhi ip, ip, #16
    add r1, r1, #16
    ldmia ip, {r0,r2,r3,ip}
    stmia r1, {r0,r2,r3,ip}
    bx lr

black:
    /* Entered by BEQ only. Restore Z so the original conditional stores run. */
    ldr ip, =state
    ldr r2, [ip,#PHOTO]
    bic r2, r2, #0x80000000
    mov ip, #256
    cmp r2, #200
    movhi ip, #255
    cmp r2, #400
    movhi ip, #253
    cmp r2, #800
    movhi ip, #252
    cmp r2, #1280
    movhi ip, #251
    cmp ip, ip
    b black_end

.macro dng table, end
    ldr r1, =\table
    ldr ip, =10000
    mov r2, #9
1:  ldr r4, [r1],#4
    stmia r3!, {r4,ip}
    subs r2, r2, #1
    bne 1b
    b \end
.endm
matrix1:
    ldr ip, =state
    ldr ip, [ip,#PHOTO]
    cmp ip, #0
    ldreq ip, =10000
    beq stock_m1
    ldr r3, [r4,#8]
    dng std_a, end_m1
matrix2:
    ldr r3, [r4,#8]
    ldr ip, =state
    ldr ip, [ip,#PHOTO]
    cmp ip, #0
    beq stock_m2
    dng day, end_m2
isp_zero_end:
    .ltorg

.global nr, ceq, matrix
nr:
    portrait stock_nr
    push {r4,r5,lr}
    mov r4, r1
    ldr r5, [r2,#0x70]
    bl stock_nr
    cmp r5, #3200
    pophs {r4,r5,pc}
    mov r0, #0
    cmp r5, #200
    strls r0, [r4]
    popls {r4,r5,pc}
    str r0, [r4,#36]
    str r0, [r4,#40]
    cmp r5, #400
    pophi {r4,r5,pc}
    mov r0, #1088
    str r0, [r4,#112]
    str r0, [r4,#116]
    str r0, [r4,#120]
    str r0, [r4,#124]
    mov r0, #724
    str r0, [r4,#128]
    lsl r0, r0, #1
    str r0, [r4,#132]
    pop {r4,r5,pc}

ceq:
#ifdef TNCS_F3
    /* Default for module-free boot, Standard and any missing layer. A
       completed module grade goes straight to ceq_end with the same r2. */
    ldr r2, [sp,#20]
    tncs_ctx r2, ip
    bne ceq_end
    ldr r0, =nodes
    add r1, r7, #0x1c
    mov ip, #96
1:  ldr r3, [r0],#4
    str r3, [r1],#4
    subs ip, ip, #1
    bne 1b
    add r1, r7, #0x1b8
    mov ip, #48
2:  ldr r3, [r0],#4
    str r3, [r1],#4
    subs ip, ip, #1
    bne 2b
    mov r3, #34
3:  str ip, [r1],#4
    subs r3, r3, #1
    bne 3b
    b ceq_end
#else
    portrait stock_ceq
    /* Preserve factory control words, scene parameters and clipping. The
       original r1 here is sp+4 and its caller continues at 3d7924. */
    bl stock_ceq
    ldr r0, =nodes
    add r1, sp, #0x20
    mov r2, #96
1:  ldr r3, [r0],#4
    str r3, [r1],#4
    subs r2, r2, #1
    bne 1b
    add r1, r1, #0x1c
    mov r2, #48
2:  ldr r3, [r0],#4
    str r3, [r1],#4
    subs r2, r2, #1
    bne 2b
    str r2, [r1]
    b ceq_end
#endif

matrix:
    /* Do not reuse a previous shot's gains after leaving Portrait/Auto. */
    tncs_ctx r2, ip
    ldreq ip, [r2,#0x3c]
    cmpeq ip, #0
    beq 8f
    ldr ip, =state
    mov r3, #0
    str r3, [ip,#PAIR]
    str r3, [ip,#SHOT_PAIR]
    portrait stock_matrix
8:
    push {r4-r9,lr}
    mov r4, r1
    mov r9, r0
    ldr r3, [r2,#0x70]
    mov r5, #0
    cmp r3, #200
    addhi r5, r5, #36
    cmp r3, #400
    addhi r5, r5, #36
    cmp r3, #800
    addhi r5, r5, #36
    mov r6, #256
    ldr r0, [r2,#0x148]
    cmp r0, #1
    bhi 3f
    /* Still setup precedes its WB write. Consume that shot's result once;
       live and movie must use the current channel, never the IIR history. */
    cmp r9, #1
    bne 1f
    ldr ip, =state
    ldr r3, [ip,#SHOT_PAIR]
    cmp r3, #0
    beq 1f
    mov r1, #0
    str r1, [ip,#SHOT_PAIR]
    mov r0, r3, lsl #16
    mov r0, r0, lsr #16
    mov r1, r3, lsr #16
    b 2f
1:  ldr r3, =0x30210730
    cmp r0, #1
    addeq r3, r3, #0x30000
    ldr r0, [r3]
    ldr r1, [r3,#4]
    /* 3.2 getter 426784 unpacks {R, Gr, Gb, B}: R low, B high. */
    mov r0, r0, lsl #16
    mov r0, r0, lsr #16
    mov r1, r1, lsr #16
2:  cmp r0, #64
    cmphs r1, #64
    blo 3f
    cmp r0, #4096
    cmplo r1, #4096
    bhs 3f
    mov r3, #144
    mov r0, r0, lsl #8
    mov r2, #0
4:  mul ip, r3, r1
    cmp r0, ip
    blo 5f
    add r2, r2, #1
    add r3, r3, #32
    cmp r2, #10
    blo 4b
5:  ldr r3, =mired
    ldr r6, [r3,r2,lsl #2]
3:  ldr r7, =d65
    ldr r8, =stda
    add r7, r7, r5
    add r8, r8, r5
    mov r9, #3
6:  mov r5, #512
    mov r3, #3
7:  ldr r0, [r7],#4
    ldr r1, [r8],#4
    sub r0, r0, r1
    mov r1, r1, lsl #8
    mla r2, r0, r6, r1
    add r2, r2, #128
    mov r2, r2, asr #8
    sub r5, r5, r2
    str r2, [r4,#36]
    str r2, [r4],#4
    subs r3, r3, #1
    bne 7b
    /* Packed order: RR / GG / BB first. Correct +/-1 rounding error. */
    ldr r0, [r4,#-12]
    add r0, r0, r5
    str r0, [r4,#-12]
    str r0, [r4,#24]
    subs r9, r9, #1
    bne 6b
    pop {r4-r9,pc}
    .ltorg

#include "tncs_awb.inc"
#ifdef TNCS_F3
#include "isp_live_ceq.S"
#endif
#ifdef TNCS_V57
#include "isp_live_gain.S"
#endif
#include "tables.inc"
high: .word 840,33,880,2,960,34
low1: .word 200,1,128,2,32,0
low2: .word 320,2,160,2,32,0
yc: .word -86,256,256,-42, -87,276,272,-41, -84,304,288,-37
std_a: .word 14082,-5863,31,-2470,12946,1252,-311,1207,6047
day: .word 9476,-3182,-765,-2613,10958,1893,-449,1315,5268
