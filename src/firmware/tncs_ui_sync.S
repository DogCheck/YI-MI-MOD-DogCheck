/* 3.2-f3 MAIN, 5a494. The V57 module replaces both draw callbacks and
 * both copy calls, but takes the same screen semaphore as stock. */
.syntax unified
.arm
.text
.balign 4
.global ui_screen_wait
ui_screen_wait:
    ldr     ip, =0xc1557b48
    ldrb    ip, [ip]
    cmp     ip, #0
    bne     wait_sem            /* initialized: untouched arguments and LR */
    push    {r5,lr}
    bl      wait_sem            /* never wait with dispatch disabled */
    cmp     r0, #0
    popne   {r5,pc}
#ifndef TNCS_V61
    /* From V61 any real redraw may be the first DMA user, not just LV. */
    ldr     ip, =0xc09bc0dc
    ldr     ip, [ip]
    ldr     r5, =0xc09b8088
    cmp     ip, r5
    popne   {r5,pc}
#endif
    cmp     r4, #0              /* same slot selection as 5a49c */
    ldreq   ip, =0xc1417dcc
    ldrne   ip, =0xc1417eac
    ldr     ip, [ip]
    cmp     ip, #0
    popeq   {r5,pc}
    ldr     ip, =0xc15bc20c     /* dis_dsp is not nestable */
    ldr     ip, [ip]
    cmp     ip, #0
    popne   {r5,pc}
    push    {r0-r3}
    bl      dis_dsp
    cmp     r0, #0
    bne     done
    ldr     r5, =0xc1557b48
    ldrb    r0, [r5]
    ldr     r1, =0xc140e730
    ldr     r2, =0xc140e5d4
    ldr     r1, [r1]
    ldr     r2, [r2]
    orr     r0, r0, r1
    orrs    r0, r0, r2         /* don't replace existing/incomplete handles */
    bne     release
    bl      create_dma          /* IRQ setup + nonblocking RTOS allocation */
    cmp     r0, #0
    moveq   r0, #1
    strbeq  r0, [r5]           /* make both handles visible before dispatch */
    beq     release

    /* The driver stores each allocation result even on failure. Only
     * error 4 has a newly created flag. Leave the native retry intact. */
    cmp     r0, #4
    ldreq   r0, =0xc140e730
    ldreq   r0, [r0]
    bleq    delete_flag
    ldr     r1, =0xc140e730
    ldr     r2, =0xc140e5d4
    mov     r0, #0
    str     r0, [r1]
    str     r0, [r2]
release:
    bl      ena_dsp
done:
    pop     {r0-r3,r5,pc}
.ltorg
