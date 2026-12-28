/* Experimental: unlock shutter speeds beyond 1/4000 on the author's 3.2+ (3.2-f3) firmware.
 *
 * Same runtime patch as src/module/shutter.c (proven in the simulator on 3.2-f2).
 * The 3.2-f3 firmware has identical instruction words at all these places.
 * Called once from ext_begin(); writes RAM only, never the flash.
 */
#include "../module/mod.h"
#include "soft_peak.h"

/* 57 original codes + 69, 70, 71 (1/5000, 1/6400, 1/8000) */
static const u32 shutter_codes[60] = {
    77, 72, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 16, 17, 18, 20,
    21, 22, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 40,
    41, 43, 45, 46, 47, 49, 50, 51, 53, 54, 55, 57, 58, 60, 62, 64, 65, 67,
    68, 69, 70, 71
};

static const char nm_5000[] = "5000";
static const char nm_6400[] = "6400";
static const char nm_8000[] = "8000";
static const u32 shutter_names[60] = {
    0x61A2D8, 0x61A2DD, 0x61A274, 0x61A278, 0x61A27C, 0x61A280, 0x61A284, 0x61A288,
    0x61A28C, 0x61A290, 0x61A294, 0x61A2E2, 0x61A2E5, 0x61A2E8, 0x61A2EB, 0x61A2EE,
    0x61A2F3, 0x61A2F8, 0x61A2FB, 0x61A300, 0x61A305, 0x61A298, 0x61A29C, 0x61A2CC,
    0x61A2A0, 0x61A2CE, 0x61A2D0, 0x61A2D2, 0x61A2D4, 0x61A2D6, 0x61A308, 0x61A30B,
    0x61A30E, 0x61A311, 0x61A314, 0x61A317, 0x61A31A, 0x61A31D, 0x61A320, 0x61A323,
    0x61A2A4, 0x61A2A8, 0x61A2AC, 0x61A2B0, 0x61A2B4, 0x61A2B8, 0x61A2BC, 0x61A2C0,
    0x61A2C4, 0x61A2C8, 0x61A326, 0x61A32B, 0x61A330, 0x61A335, 0x61A33A, 0x61A33F,
    0x61A344, (u32)nm_5000, (u32)nm_6400, (u32)nm_8000
};

#define SH_FAST_END     0x12CF64u
#define SH_SLOW_END     0x12D000u
#define SH_TABLE_LIT1   0x12D6E8u
#define SH_TABLE_LIT2   0x129954u
#define SH_TABLE_LIT3   0x1333E0u
#define SH_NAME_LIT1    0x129958u
#define SH_NAME_LIT2    0x12D760u
#define SH_NAME_LIT3    0x12F300u
#define SH_TEXT_LOOP    0x129848u

/* ---- automatic exposure beyond 1/4000 (P/A/E auto) ---------------------------
 * The AE program line (mode != M) maps the metered EV index to the automatic
 * shutter word (= 10,000,000 / exposure_us) via the 68-entry table at 0x861B2C
 * (8 bytes per entry: s16 key at +0, u32 word at +4).  On a saturated bright
 * scene the AE index tops out at 12253, while the table only returned 40000
 * (1/4000) for keys >= 12424.  Lowering the three keys 58..60 to
 * 12100 / 12140 / 12200 keeps the table sorted and makes that same bright
 * index hit entry 61 -> 80000 (1/8000); indices 12100..12139 -> 50000 and
 * 12140..12199 -> 64000.
 * The live-view shutter label is further guarded in 0x133CDC:
 *   if ((word - 10) >= *(0x134748)) skip drawing   (original 39991)
 * so values over 1/4000 were never redrawn; raise that literal to 0x7FFFFFFF.
 * RAM only; original words are verified first. */
static int auto_shutter_install(void)
{
    if (MEM32(VIEW + 0x0861CFCu) != 0x00003088u) return 0;   /* 12424 */
    if (MEM32(VIEW + 0x0861D04u) != 0x000031D2u) return 0;   /* 12754 */
    if (MEM32(VIEW + 0x0861D0Cu) != 0x0000333Eu) return 0;   /* 13118 */
    if (MEM32(VIEW + 0x00134748u) != 0x00009C37u) return 0;
    MEM32(VIEW + 0x0861CFCu) = 0x00002F44u;  /* key 12100 -> word 40000 */
    MEM32(VIEW + 0x0861D04u) = 0x00002F6Cu;  /* key 12140 -> word 50000 */
    MEM32(VIEW + 0x0861D0Cu) = 0x00002FA8u;  /* key 12200 -> word 64000 */
    MEM32(VIEW + 0x00134748u) = 0x7FFFFFFFu;
    dcache_drop(0x0861CFCu, 0x0861D0Fu);
    dcache_drop(0x00134748u, 0x0013474Bu);
    icache_flush();
    return 1;
}

void shutter_install(void)
{
    if (MEM32(VIEW + SH_FAST_END) != 0xE3510039u) return;
    if (MEM32(VIEW + SH_SLOW_END) != 0xE3510038u) return;
    if (MEM32(VIEW + SH_TABLE_LIT1) != 0x61A374u) return;
    if (MEM32(VIEW + SH_NAME_LIT1) != 0xC09B7FA4u) return;
    if (MEM32(VIEW + SH_TEXT_LOOP) != 0xE3500039u) return;

    MEM32(VIEW + SH_TABLE_LIT1) = (u32)shutter_codes;
    MEM32(VIEW + SH_TABLE_LIT2) = (u32)shutter_codes;
    MEM32(VIEW + SH_TABLE_LIT3) = (u32)shutter_codes;
    MEM32(VIEW + SH_NAME_LIT1) = (u32)shutter_names;
    MEM32(VIEW + SH_NAME_LIT2) = (u32)shutter_names;
    MEM32(VIEW + SH_NAME_LIT3) = (u32)shutter_names;
    MEM32(VIEW + SH_FAST_END) = 0xE351003Cu;   /* cmp r1, #0x3C */
    MEM32(VIEW + SH_SLOW_END) = 0xE351003Bu;   /* cmp r1, #0x3B */
    MEM32(VIEW + SH_TEXT_LOOP) = 0xE350003Cu;  /* cmp r0, #0x3C */

    dcache_drop(SH_FAST_END, SH_FAST_END + 3);
    dcache_drop(SH_SLOW_END, SH_SLOW_END + 3);
    dcache_drop(SH_TABLE_LIT1, SH_TABLE_LIT1 + 3);
    dcache_drop(SH_TABLE_LIT2, SH_TABLE_LIT2 + 3);
    dcache_drop(SH_TABLE_LIT3, SH_TABLE_LIT3 + 3);
    dcache_drop(SH_NAME_LIT1, SH_NAME_LIT1 + 3);
    dcache_drop(SH_NAME_LIT2, SH_NAME_LIT2 + 3);
    dcache_drop(SH_NAME_LIT3, SH_NAME_LIT3 + 3);
    dcache_drop(SH_TEXT_LOOP, SH_TEXT_LOOP + 3);
    icache_flush();
    auto_shutter_install();
}

/* 3.2-f3, still live view: monit_ae (362010) -> 365344 -> 364060
 * -> 362FD8. At 36306C the firmware is about to load the number of
 * qualifying AE evaluations before it ramps the correction UP. It is
 * neither a delay in milliseconds nor the screen task's timeout.
 * Only substitute this load. Never edit the shared tuning table, write
 * measured values, start a second AE job or change the exposure limits. */
#define AE_CONFIRM_LOAD 0x0036306Cu
#define AE_PROFILE      0xC14708D0u
#define AE_STATE        0xC14707E0u
volatile u32 meter_fast_hits;
extern void meter_confirm_v(void);

/* Saved LR offsets relative to SP at the replaced LDR:
 * 362FD8 pushes 7 registers (LR at +24); 364060 pushes 10 and reserves
 * 16 bytes (its LR at +28 +16 +36). Check the inner caller first. */
__attribute__((used, noinline))
static u32 meter_confirm(u32 profile, u32 state, u32 ratio, const u32 *frame)
{
    u32 count = MEM32(profile + 0x40u);
    if (count != 4u || profile != AE_PROFILE || state != AE_STATE ||
        frame[6] != 0x3640E4u || frame[20] != 0x3653C8u)
        return count;

    /* Match the measured still profile. Leave its central band (78..132)
     * alone. At <=10 or >=1000 stock already doubles the counter; do not
     * turn a single flash into a confirmed change. */
    if (ratio <= 10u || ratio >= 1000u || (ratio >= 78u && ratio <= 132u) ||
        MEM32(profile + 0x0Cu) != 1000u || MEM32(profile + 0x1Cu) != 10u ||
        MEM32(profile + 0x18u) != 132u || MEM32(profile + 0x28u) != 78u)
        return count;
    if (PAGE_NOW != PHOTO_PAGE || MOVIE || MEM32(0xC09C3038u) != 1u ||
        MEM32(0xC14696E0u) != 2u || MEM8(state + 0xE6u) != 0u ||
        MEM32(0xC1513908u) || MEM32(0xC15147B4u) || MEM32(0xC15147B8u) ||
        MEM32(0xC15147C0u) == 2u || MEM8(0xC1514787u))
        return count;

    if (MEM32(state + 0x18u) == 1u) ++meter_fast_hits;
    return 2u;
}

/* B, not BL: preserve LR and all registers except the original LDR's r1.
 * The next stock instruction is CMP r0,r1 and replaces all NZCV flags. */
__asm__(
    ".text\n"
    ".balign 4\n"
    ".global meter_confirm_v\n"
    "meter_confirm_v:\n"
    "  push {r0-r3, r12, lr}\n"
    "  mov r0, r6\n"
    "  mov r1, r5\n"
    "  mov r2, r7\n"
    "  add r3, sp, #24\n"
    "  bl meter_confirm\n"
    "  str r0, [sp, #4]\n"
    "  pop {r0-r3, r12, lr}\n"
    "  ldr pc, =0x00363070\n"
    ".ltorg\n"
);

/* Called with dispatch disabled in ext_begin, before its I-cache flush. */
u32 meter_fast_install(void)
{
    u32 delta = (u32)meter_confirm_v - (AE_CONFIRM_LOAD + 8u);
    if ((delta & 3u) || delta >= 0x02000000u) return 0;
    u32 branch = 0xEA000000u | (delta >> 2);
    if (MEM32(VIEW + 0x362FD8u) != 0xE92D4CF0u ||
        MEM32(VIEW + 0x364060u) != 0xE92D4FF2u ||
        MEM32(VIEW + 0x364064u) != 0xE24DD010u ||
        MEM32(VIEW + 0x3640E0u) != 0xEBFFFBBCu ||
        MEM32(VIEW + 0x3653C4u) != 0x1BFFFB25u ||
        MEM32(VIEW + 0x363068u) != 0xE5950018u ||
        MEM32(VIEW + 0x363070u) != 0xE1500001u ||
        MEM32(VIEW + 0x36309Cu) != 0xE1500001u) return 0;
    if (MEM32(VIEW + AE_CONFIRM_LOAD) == branch) return 1;
    if (MEM32(VIEW + AE_CONFIRM_LOAD) != 0xE5961040u) return 0;
    MEM32(VIEW + AE_CONFIRM_LOAD) = branch;
    dcache_drop(AE_CONFIRM_LOAD, AE_CONFIRM_LOAD + 3u);
    return MEM32(VIEW + AE_CONFIRM_LOAD) == branch;
}

/* 3.2-f3 screen task only. 28930 and 289A0 set r4=165, r5=0xC9
 * after a repeating draw. A timeout at 288D4 reuses the previous event
 * word at sp+4 and takes the normal screen task through 5A484. Do not
 * manufacture events, call UI code from AE, or modify the RTOS function.
 * The author mutes the stock drawing but still runs 129700, then copies
 * its text into the ES box. C15147F8 is the last processed magnitude.
 */
#define ES_WAIT_SITE     0x000288D4u
#define ES_REPEAT_FN     0x0012AAB8u
#define ES_SLICE_MS      33
#define ES_TIMEOUT       (-50)
typedef s32 (*screen_wait_fn)(u32, u32, u32, u32 *, s32);
#define SCREEN_WAIT ((screen_wait_fn)0x001959B4u)
volatile u32 es_wait_count, es_early_count;

static int photo_repeat(void)
{
    return PAGE_NOW == PHOTO_PAGE && !MOVIE &&
           MEM32(0xC1417DCCu) == ES_REPEAT_FN && MEM8(0xC1417DD4u) == 1u &&
           (MEM32(0xC1417DD0u) & 1u) && !MEM32(0xC1424B10u) &&
           !MEM32(0xC151475Cu) && !MEM32(0xC15147B4u) && !MEM32(0xC15147B8u) &&
           MEM32(0xC15147C0u) != 2u && !MEM8(0xC1514787u) &&
           (!MEM32(0xC1513908u) || (sp_ready && sp_on && sp_wait_ms && MEM32(0xc09c306cu)==1));
}

/* Original five-argument ABI. One-shot, infinite, other pages and all
 * non-timeout returns (including real key/page events) pass unchanged. */
static s32 es_screen_wait(u32 id, u32 bits, u32 mode, u32 *events, s32 timeout)
{
    u32 budget = (sp_ready && sp_on) ? sp_wait_ms : 0u;
    int es = MEM32(0xC09C3038u) <= 2u;
    if (timeout != 165 || bits != 0xC9u || mode != 1u || !events ||
        !(*events & 6u) || (!es && !budget) || !photo_repeat())
        return SCREEN_WAIT(id, bits, mode, events, timeout);

    if (es) ++es_wait_count;
    for (s32 left = timeout; left > ES_SLICE_MS; ) {
        s32 slice=ES_SLICE_MS;
#ifdef SP3_FAST
        /* Never round a short MF deadline up to a full ES slice. The first
         * real key/page event still wins; no spin loop and no fake events. */
        s32 remaining=(s32)budget-(timeout-left);
        if (remaining>0 && remaining<slice) slice=remaining;
#endif
        s32 rc = SCREEN_WAIT(id, bits, mode, events, slice);
        if (rc != ES_TIMEOUT) return rc;
        left -= slice;
        if (!photo_repeat()) return SCREEN_WAIT(id, bits, mode, events, left);
#ifdef SP3_FAST
        if (budget && (!sp_on || !sp_wait_ms))
            return SCREEN_WAIT(id, bits, mode, events, left);
#endif
        /* Only a successful MF scan arms the next early wake. Never touch
         * event bits, and always give actual RTOS events priority. */
        if (budget && sp_on && sp_wait_ms && (u32)(timeout-left) >= budget)
            return rc;
        if (!es || MEM32(0xC09C3038u) > 2u) continue;
        u32 value = MEM32(0xC1406890u) & 0x7FFFFFFFu;
        if (value >= 10u && value <= 80000u && value != MEM32(0xC15147F8u)) {
            ++es_early_count;
            return rc;
        }
    }
    return SCREEN_WAIT(id, bits, mode, events, ES_SLICE_MS);
}

u32 es_refresh_install(void)
{
    u32 delta = (u32)es_screen_wait - (ES_WAIT_SITE + 8u);
    if ((delta & 3u) || delta >= 0x02000000u) return 0;
    u32 branch = 0xEB000000u | (delta >> 2);
    if (MEM32(VIEW + 0x288C4u) != 0xEB0F23C0u ||
        MEM32(VIEW + 0x288CCu) != 0xE58D4000u ||
        MEM32(VIEW + 0x288D0u) != 0xEB0335AFu ||
        MEM32(VIEW + 0x288D8u) != 0xE1B07000u ||
        MEM32(VIEW + 0x288F4u) != 0xE3770032u ||
        MEM32(VIEW + 0x28930u) != 0xE3A040A5u ||
        MEM32(VIEW + 0x289A0u) != 0xE3A040A5u ||
        MEM32(VIEW + 0x12991Cu) != 0xC15147F8u ||
        MEM32(VIEW + 0x7DA90u) != 0xC1406890u) return 0;
    if (MEM32(VIEW + ES_WAIT_SITE) == branch) return 1;
    if (MEM32(VIEW + ES_WAIT_SITE) != 0xEB05B436u) return 0;
    MEM32(VIEW + ES_WAIT_SITE) = branch;
    dcache_drop(ES_WAIT_SITE, ES_WAIT_SITE + 3u);
    return MEM32(VIEW + ES_WAIT_SITE) == branch;
}
