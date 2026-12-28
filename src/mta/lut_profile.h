#ifndef LUT_PROFILE_H
#define LUT_PROFILE_H

struct profile {
    u8 rec[89], matrices, pad[2];
    u32 black, matrix, gamma, mode, key;
    u16 coeff[10];
    u8 label[220];   /* 88x20 bitmap. Embedded slot uses an extra 220 bytes. */
};
_Static_assert(sizeof(struct profile)==352 && __builtin_offsetof(struct profile,label)==132, "profile ABI");
extern const struct profile std_record;
enum { COLORS=7, ALL_SAT=3*COLORS, MIX=ALL_SAT+1, TUNES=MIX+1 };
typedef signed char Grade[TUNES];

#ifdef LUT_ISP_V1
#include <stddef.h>
int isp1_bound(void);
u32 isp1_ceq(void),isp1_roll(void);
void isp1_press(const volatile u32 *(*)(void));
void isp1_status(size_t *,void (*)(size_t *,const char *),void (*)(size_t *,u32),
                 const volatile u32 *(*)(void));
int isp1_prepare(const struct profile *,const signed char *,const volatile u32 *,int);
void isp1_tick(void),isp1_request(u32);
extern volatile u32 isp1_updates;
#endif
#endif
