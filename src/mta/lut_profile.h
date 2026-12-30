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

u32 photo_id(const volatile u8 *dir,const volatile u8 *name);
u32 disk_key(u32 id,const char *index);

extern volatile u32 preview_ready,preview_on,preview_frames;
extern volatile s32 preview_delta;
/* One aligned byte shared by AE and the photo HUD. Zero = no reading,
 * 1..31 = -5..+5 EV in third stops, 16 = balanced. */
extern volatile u8 manual_meter;
#define NATIVE_AUTO_ISO MEM32(0xC150F9F0u)
#if LUT_TNCS == 59
u32 hud_auto_iso(void);
#define HUD_AUTO_ISO hud_auto_iso()
#else
#define HUD_AUTO_ISO NATIVE_AUTO_ISO
#endif

#ifdef LUT_STOCK_RESTORE
enum { STOCK_READY=0, STOCK_WAIT=1, STOCK_FAILED=2 };
extern volatile u32 stock_state;
u32 stock_isp_resume(volatile u32 *state, u32 tick);
#endif

#if defined(LUT_ISP_V1) || defined(LUT_TNCS)
#define LUT_GRADE 1
#include <stddef.h>
#if defined(LUT_ISP_SYNC) || defined(LUT_ISP_MAIN) || defined(LUT_TNCS)
/* These variants check the installed MAIN before the v149 entry runs. */
#define LUT_ISP_ONLY 1
#endif
#ifdef LUT_ISP_SYNC
struct isp_sync_state {
    u32 owner, gain, end, changed, epoch, deferred, installed, band_live, band_still;
};
extern volatile struct isp_sync_state isp_sync;
int isp_sync_match(void);
void isp_sync_install(void);
#endif
int isp1_bound(void);
u32 isp1_exposure_key(u32);
u32 isp1_ceq(void),isp1_roll(void);
void isp1_press(const volatile u32 *(*)(void));
void isp1_status(size_t *,void (*)(size_t *,const char *),void (*)(size_t *,u32),
                 const volatile u32 *(*)(void));
int isp1_prepare(const struct profile *,const signed char *,const volatile u32 *,int);
void isp1_tick(const volatile u32 *(*)(void)),isp1_request(u32);
#ifdef LUT_TNCS
#define TNCS_STRING(v) #v
#define TNCS_EXPAND(v) TNCS_STRING(v)
#define TNCS_LABEL TNCS_EXPAND(LUT_TNCS)
int tncs_match(void);
#elif defined(LUT_ISP_MAIN)
int isp13_match(void);
#else
void isp1_live_nr(void);
#endif
extern volatile u32 isp1_updates;
#endif
#endif
