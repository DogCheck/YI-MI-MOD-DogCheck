/* Runs inside v149's ARM playback loader, after the original cache reset.
 * r4/r5 are the two unsigned halfwords read by both 796e0 and 7a0bc. */
.syntax unified
.arm
.section .text.entry,"ax",%progbits
.global play_main_size
play_main_size:
    cmp r4, #5184
    cmpls r5, #5184
    bhi play_full
    cmp r4, #0
    cmpne r5, #0
    beq play_full
    sub r0, r7, #0x18
    b play_type

/* A cropped panorama can be shorter than the sensor. Never substitute a
 * differently shaped MPF image: the GUI already sized the destination
 * using the main JPEG. r4/r5 now hold scratch values, use their saved copy. */
.global play_preview_size
play_preview_size:
    cmp r2, #0
    cmpne r3, #0
    beq play_full
    cmp r2, #1920
    cmpls r3, #1440
    bhi play_full
    ldr r0, [sp, #16]
    ldr r1, [sp, #20]
    cmp r2, r0
    cmpls r3, r1
    bhi play_full
    mul ip, r2, r1
    mul r1, r3, r0
    cmp ip, r1
    bne play_full
    tst r2, #15
    b play_height_check
