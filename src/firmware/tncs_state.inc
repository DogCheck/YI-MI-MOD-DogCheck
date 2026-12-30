/* Shared ABI: legacy V57 colour region and its V59 shutter-side producer. */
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

.macro automatic tmp, fallback
#ifdef TNCS_F3
    ldr \tmp, =0xc14696e0
    ldr \tmp, [\tmp]
    cmp \tmp, #5
    beq \fallback
#endif
    ldr \tmp, =0xc1469728
    ldr \tmp, [\tmp]
    tncs_mode \tmp
    ldreq \tmp, =0xc1469720
    ldreq \tmp, [\tmp]
    cmpeq \tmp, #0
    bne \fallback
.endm
