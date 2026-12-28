#ifndef SOFT_PEAK_H
#define SOFT_PEAK_H
#include "../module/mod.h"

/* All settings live in RAM; no properties are stored or overwritten. */
extern volatile u32 sp_on, sp_color, sp_level, sp_ready, sp_frames, sp_marks;
extern volatile u32 sp_state, sp_cost, sp_wait_ms;
#ifdef SP3_FAST
extern volatile u32 sp_gap_ms;
#endif
extern const u8 sp_ink[5];
extern void sp_post_v(void);
/* 0: eligible; 1: not manual focus; 2: native peaking selected. */
u32 sp_focus(void);
/* Validated, read-only 720x480 live YUV plane, or null. */
const volatile u32 *sp_source(void);
#endif
