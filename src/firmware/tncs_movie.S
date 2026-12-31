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
    b       native_args         /* original BL target, LR still 0x3d6cbc */
