/* 3.2-f3 MAIN: 0x22ee14 has already filled the 36-word NR block at sp+8.
 * Both AcqMov callers use kind 3, even before the movie flag is visible.
 * Stock 0x3e5ad0 only edits kind 1. Keep the video provider's result and
 * rejoin the single native writer without applying the still-gain override. */
.syntax unified
.arm
.text
.balign 4
.global movie_nr
movie_nr:
    cmp     r6, #3
    beq     nr_done
#ifdef TNCS_V61
    /* SetMonit and subsequent monitor rebuilds can precede the first AE
     * sample. Keep the provider's complete bank-0 block even when the
     * still gain is zero. Do not disturb ip=8 for native_args. */
    cmp     r6, #0
    ldrbeq  r0, [r5, #0x148]
    cmpeq   r0, #0
    beq     nr_done
#endif
    b       native_args         /* original BL target, LR still 0x3d6cbc */
