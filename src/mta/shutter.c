/* Experimental: unlock shutter speeds beyond 1/4000 on the author's 3.2+ (3.2-f3) firmware.
 *
 * Still flash uses the same 1/12500 endpoint as ordinary stills.
 * Called once from ext_begin(); writes RAM only, never the flash.
 */
#include "../module/mod.h"
#include "soft_peak.h"
#include "ram_words.h"
#ifdef LUT_PAGE
#include "lut_profile.h"
#endif

#ifdef SHUTTER_12500
extern const u32 shutter_codes[60];
extern const struct word preview_code[12];
#else
#include "shutter_codes.h"
#endif
#ifdef SHUTTER_12500
static u32 install_branch(const struct word *code, u32 n, u32 dst, u32 op);
extern void still_limits_v(void);
/* 367738: the still builder has computed Tv (r11..r9) and Sv (r10..r8)
 * ranges and is loading the optional minimum speed in us. Adjust only
 * this program, not user settings. IP is scratch; 36773C replaces NZCV. */
__asm__(
    ".text\n.balign 4\n.global still_limits_v\nstill_limits_v:\n"
    "  ldr r0,[r7,#0xec]\n"
    "  ldr ip,[r6,#0x5c]\n"  /* 0: automatic Tv, 1: S, 2: M */
    "  cmp ip,#1\n"
    "  blo 1f\n"
    "  bxhi lr\n"
    /* Ignore an incompatible floor on S. At the flash endpoint keep
     * the stock +/-170 Tv tolerance from going faster than 80 us. */
    "  ldr ip,[r7,#0x40]\n"
    "  cmp r0,ip\n"
    "  movlo r0,#0\n"
    "  cmp ip,#80\n"
    "  bxne lr\n"
    "  ldr ip,[r7,#0x2c]\n"
    "  cmp ip,#1\n"
    "  ldrshls r11,[r6]\n"
    "  movls r9,r11\n"
    "  bx lr\n"
    "1:\n"
#if LUT_TNCS == 59
    /* 367F3C stores the focal-length based Tv knee (10/s), not a hard
     * floor. Without lens data a zero knee defers ISO gain to ~60 s.
     * Only supply a missing knee on ordinary still Auto ISO curves. */
    "  ldr ip,[r6,#0x48]\n"
    /* The ordinary AUTO table now accepts explicit caps through ISO 25600.
     * Retain its original 3200 default when Sv has no configured ceiling. */
    "  cmp ip,#102\n"
    "  bne 3f\n"
    "  cmp r8,#13312\n"
    "  movhi r8,#10240\n"
    "3:\n"
    "  sub ip,ip,#101\n"
    "  cmp ip,#1\n"
    "  bhi 2f\n"
    "  ldr ip,[r7,#0x10]\n"
    "  cmp ip,#0\n"
    "  ldreq ip,[r7,#0x44]\n"
    "  cmpeq ip,#0\n"
    "  ldreq ip,[r6,#0x2c]\n"
    "  cmpeq ip,#0\n"
    "  ldreq ip,[r6,#8]\n"
    "  tsteq ip,#2\n"
    "  moveq ip,#600\n"
    "  streq ip,[r6,#0x2c]\n"
    "2:\n"
#endif
    /* Automatic Tv: a nonzero floor must not exceed the flash ceiling.
     * Use the same flash-active flag as 368948, including auto flash. */
    "  ldr ip,[r6,#8]\n"
    "  tst ip,#2\n"
    "  bxeq lr\n"
    "  cmp r0,#0\n"
    "  cmpne r0,#80\n"
    "  movlo r0,#80\n"
    "  bx lr\n"
);
#define MIN_US 80u
#else
#define MIN_US 125u
#endif
extern const u32 shutter_names[60];

#define SH_FAST_END     0x12CF64u
#define SH_SLOW_END     0x12D000u
#define SH_TABLE_LIT1   0x12D6E8u
#define SH_TABLE_LIT2   0x129954u
#define SH_TABLE_LIT3   0x1333E0u
#define SH_NAME_LIT1    0x129958u
#define SH_NAME_LIT2    0x12D760u
#define SH_NAME_LIT3    0x12F300u
#define SH_TEXT_LOOP    0x129848u

/* ---- automatic shutter labels beyond 1/4000 (P/A/E auto) ---------------------
 * The displayed word does not determine the actual shot time. The automatic
 * shutter label uses the 68-entry table at 0x861B2C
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
#ifndef SHUTTER_12500
static void auto_shutter_install(void)
{
    static const struct word old[]={
        {0x861CFC,12424},{0x861D04,12754},{0x861D0C,13118},{0x134748,39991}
    }, fast[]={
        {0x861CFC,12100},{0x861D04,12140},{0x861D0C,12200},{0x134748,0x7FFFFFFF}
    };
    if (matches(old,COUNT(old))) write_words(fast,COUNT(fast));
}

#endif
void shutter_install(void)
{
    static const struct word old[]={
#ifdef SHUTTER_12500
        /* Validate the fast end of property 0x13 before replacing any labels. */
        {0x52A728,200},{0x52A72C,156},{0x52A730,125},
        {0x864248,101},{0x86424C,0x2FDDE85F},{0x864588,102},{0x86458C,0x2FDDE85F},
        {0x861D28,130000},{0x134748,39991},
#endif
        {SH_FAST_END,0xE3510039},{SH_SLOW_END,0xE3510038},{SH_TABLE_LIT1,0x61A374},
        {SH_NAME_LIT1,0xC09B7FA4},{SH_TEXT_LOOP,0xE3500039},
#ifdef SHUTTER_12500
        {0x12D030,0xE3500029},{0x12D034,0xC3A00029},
        {0x15D1D0,0xE350002E},{0x15D1D4,0xC3A0102E},
        {0x368468,7133},{0x367C78,0xE59FC7E8},
#if LUT_TNCS == 59
        {0x367F3C,0xE584002C},{0x864590,0x28001400},
#endif
        {0x367854,0xE1C6B6BC},{0x367858,0xE1C696BE},{0x367738,0xE59700EC},
#endif
    }, extended[]={
#ifdef SHUTTER_12500
        {0x52A728,125},{0x52A72C,100},{0x52A730,80},
        /* Still P/A (101) and ordinary AUTO (102): Tv max Q10=13936 (80 us).
         * Preserve slow limits, special scenes and the separate monitor table. */
        {0x86424C,0x3670E85F},{0x86458C,0x3670E85F},
#if LUT_TNCS == 59
        {0x864590,0x34001400}, /* AUTO: same Sv range as P/A, capped by 36768C */
#endif
        {0x861D28,125000},{0x134748,124991},
        /* Flash dial index 59 -> property 71 -> 80 us. Keep the same
         * value when enabling flash after setting the shutter. Flash AE
         * uses Tv Q10; the S/M firing check uses microseconds (MOV ip,#80). */
        {0x12D030,0xE350003B},{0x12D034,0xC3A0003B},
        {0x15D1D0,0xE3500047},{0x15D1D4,0xC3A01047},
        {0x368468,13936},{0x367C78,0xE3A0C050},
#endif
        {SH_TABLE_LIT1,(u32)shutter_codes},{SH_TABLE_LIT2,(u32)shutter_codes},
        {SH_TABLE_LIT3,(u32)shutter_codes},{SH_NAME_LIT1,(u32)shutter_names},
        {SH_NAME_LIT2,(u32)shutter_names},{SH_NAME_LIT3,(u32)shutter_names},
        {SH_FAST_END,0xE351003C},{SH_SLOW_END,0xE351003B},{SH_TEXT_LOOP,0xE350003C}
    };
#ifdef SHUTTER_12500
    if (!install_branch(old,COUNT(old),(u32)still_limits_v,0xEB000000)) return;
#else
    if (!matches(old,COUNT(old))) return;
#endif
    write_words(extended,COUNT(extended));
#ifndef SHUTTER_12500
    auto_shutter_install();
#endif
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

static int still_meter(u32 program, u32 preview)
{
    /* GUI dial P/A/S/M = 1/2/3/4; the AE task uses M/P/A/S = 1/2/3/4.
     * Only the normal monitor may keep its target through the first half press. */
    u32 dial=program==5 ? 0 : program==1 ? 4 : program-1;
    u32 key=MEM32(0xC15147C8u);
    return PAGE_NOW == PHOTO_PAGE && !MOVIE && MEM32(0xC09C3038u) == dial &&
           MEM32(0xC14696E0u) == program && !MEM8(AE_STATE+0xE6u) &&
           (key-1u>=3u || (preview && key==1)) && !MEM32(0xC1513908u) &&
           !MEM32(0xC15147B4u) && !MEM32(0xC15147B8u) &&
           MEM32(0xC15147C0u) != 2u && !MEM8(0xC1514787u);
}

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
    if (!still_meter(2,0)) return count;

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

/* Called with dispatch disabled in ext_begin, before its I-cache flush.
 * The last word is the only instruction replaced by the branch. */
static u32 install_branch(const struct word *code, u32 n, u32 dst, u32 op)
{
    u32 site=code[n-1].address, delta=dst-site-8u;
    if ((delta&3u) || delta>=0x02000000u || !matches(code,n-1)) return 0;
    u32 branch=op|(delta>>2);
    if (MEM32(VIEW+site)==branch) return 1;
    if (MEM32(VIEW+site)!=code[n-1].value) return 0;
    MEM32(VIEW+site)=branch;
    dcache_drop(site,site+3);
    return MEM32(VIEW+site)==branch;
}

u32 meter_fast_install(void)
{
    static const struct word code[]={
        {0x362FD8,0xE92D4CF0},{0x364060,0xE92D4FF2},{0x364064,0xE24DD010},
        {0x3640E0,0xEBFFFBBC},{0x3653C4,0x1BFFFB25},{0x363068,0xE5950018},
        {0x363070,0xE1500001},{0x36309C,0xE1500001},{AE_CONFIRM_LOAD,0xE5961040}
    };
    return install_branch(code,COUNT(code),(u32)meter_confirm_v,0xEA000000);
}

#ifdef LUT_PAGE
/* 3.2-f3 monit_ae -> 365344 -> 364060 -> 363518. Match the capture
 * program in Bv (Q10), not the rounded shutter label. Do not call the
 * capture job: even its target calculation writes shared meter state. */
struct ae_row { s16 bv, av, tv, sv, nd, pad; u32 iris, flags; };
_Static_assert(sizeof(struct ae_row)==20,"AE program stride");
#define CAPTURE_LINE ((const volatile struct ae_row *)0xC146F80Cu)
#define SCENE_BV ((s16)MEM16(0xC14C71F6u))
extern void preview_v(void);
volatile u32 preview_ready, preview_on, preview_frames;
volatile s32 preview_delta;
volatile u8 manual_meter;
#if LUT_TNCS == 59
static volatile u32 manual_lens_sample;
static int manual_lens(void) {
    u32 lens=MEM32(0xc14ac70cu);
    return !MEM8(0xc09b7eebu) && !MEM32(0xc15147b0u) && lens!=3 && lens!=5 &&
           MEM32(0xc147000cu)==1 && !MEM32(0xc1401124u) && MEM32(0xc15147c8u)-1u>=3;
}
u32 hud_auto_iso(void) {
    u32 v=manual_lens_sample;
    return v && (v>>16)==MEM32(0xc09c3038u) && manual_lens() ? v&65535 : NATIVE_AUTO_ISO;
}
/* The idle no-contact monitor can leave the previous ISO in the GUI.
 * Evaluate the still curve into a private row, never the exposure job. */
static void sample_iso(s32 bv) {
    struct ae_row row={0};
    ((void (*)(s32,const volatile struct ae_row *,struct ae_row *,s32))0x3693b0u)(bv,CAPTURE_LINE,&row,-32768);
    if(row.sv<5120 || row.sv>13312) return;
    u32 iso=((u32 (*)(s32))0x366950u)(row.sv);
    const u32 (*steps)[2]=(const u32 (*)[2])0x864aa4u;
    for(int i=0;i<25;i++) if(iso>=steps[i][0]) {
        manual_lens_sample=(MEM32(0xc09c3038u)<<16)|steps[i][1];return;
    }
}
#endif

/* Sv = 5 + log2(ISO/100). Normalize in Q15, then take ten binary
 * fractional bits. The squared mantissa fits in u32; no floating point. */
static s32 iso_sv(u32 iso)
{
    u32 x=(iso<<15)/100;
    s32 sv=5*1024;
    while (x>=65536) { x>>=1; sv+=1024; }
    for (u32 bit=512;bit;bit>>=1) {
        x=(x*x)>>15;
        if (x>=65536) { x>>=1; sv+=bit; }
    }
    return sv;
}

__attribute__((used,noinline))
static s32 preview_target(s32 target, u32 input, u32 state, const u32 *frame, s32 current)
{
    /* At the replaced LDRSH the saved LR offsets are 32, 36+52 and
     * 36+56+24. The monitor and its settings are on the caller's stack. */
    if (state!=AE_STATE || frame[8]!=0x3640B0 || frame[22]!=0x3653C8 ||
        frame[29]!=0x3620B0 || input!=(u32)frame+0x370) return target;
    u32 snap=MEM32(input+0x78);
    if (MEM32(input+0x74) || snap!=(u32)frame+128 || MEM32(snap+0x10)) goto unavailable;
    u32 program=MEM32(snap+0x1C), iso=MEM32(snap+0x44);
    int estimate=0;
#if LUT_TNCS == 59
    estimate=!iso && manual_lens() && (program!=5 || MEM32(snap+0x20)==0x7f);
#endif
    if (program!=1 && !preview_on && !estimate) goto unavailable;
    if (program-1u>3u && !(program==5 && estimate)) goto unavailable;
    if (!still_meter(program,1) || HDR || iso!=MEM32(0xC1401124) ||
        iso!=MEM32(0xC1469708)) goto unavailable;

    /* 3698F4 compresses only monitor compensation above +1 EV to 75%.
     * The HUD allows up to +5 EV. Restore the missing quarter once. */
    s32 ev=(s32)MEM32(snap+0x30);
    s32 wanted=target-(ev>10 && ev<=50 ? ((ev-10)*256+5)/10 : 0);
    if ((program==1 || program==4) && MEM32(snap+0x40)-MIN_US>60000000u-MIN_US) goto unavailable;
    s32 high=CAPTURE_LINE->bv, low=high;
    const volatile struct ae_row *p=CAPTURE_LINE;
    for (;; ++p) {
        if (p==CAPTURE_LINE+100) goto unavailable;
        s32 a=p->av, sensitivity=p->sv;
        if (!a && !sensitivity) break;
        s32 bv=p->bv, t=p->tv;
        /* S at extended ISO 100 inserts a one-stop gain reset per iris step. */
        if (sensitivity<=0 || bv!=a+t+p->nd-sensitivity) goto unavailable;
        if (bv>low) {
            if (program==4 && sensitivity==5120 && bv-low==1024) continue;
            goto unavailable;
        }
        if (program==1 && (t!=CAPTURE_LINE->tv || a!=CAPTURE_LINE->av)) goto unavailable;
        /* 36942C: a discrete segment uses the nearer row, not interpolation. */
        if (p!=CAPTURE_LINE && bv<wanted && wanted<low && (p[-1].flags&0x20))
            wanted=wanted>(low+bv)/2 ? low : bv;
        low=bv;
    }
    /* 367A10 and 367A84 tag fixed Tv and manual Av independently of
     * program ID. S can have a locked iris and a clipped +/-170 Tv band. */
    if (p<CAPTURE_LINE+2) goto unavailable;
    s32 span=CAPTURE_LINE->tv-p[-1].tv;
    if (program==4) {
        if ((u32)span>340 || MEM32(0xC1470B20u)!=0x57FFA801u || MEM32(0xC1470B2Cu)==100) goto unavailable;
    } else {
        if (program!=1 && span<=340) goto unavailable;
        /* Only fixed-ISO M repeats a single Bv outside S. */
        if ((low==high)!=(program==1 && iso)) goto unavailable;
    }
    s32 first=CAPTURE_LINE->sv, last=p[-1].sv;
    if (!iso) {
        if (first<5120 || last>13312 || first+(program!=4)>last) goto unavailable;
    } else {
        if (iso-3u>6 && iso!=31 && iso!=36) goto unavailable;
        s32 sv=(iso==36?13:iso==31?12:iso+2)<<10;
        if (iso==3 && MEM16(0xC1470B24u)==6144) sv=6144;
        if (first!=sv || last!=sv) goto unavailable;
    }
#if LUT_TNCS == 59
    if(estimate) sample_iso(wanted>high?high:wanted<low?low:wanted);
    else manual_lens_sample=0;
    if(program==5 || (!preview_on && program!=1)) {manual_meter=0;return target;}
#endif
    if (program==1) {
        /* The monitor target already includes compensation. Read the signed
         * scene Bv from this sensor frame, before compensation or clipping. */
        s32 scene=SCENE_BV;
        if (scene==-32768) goto unavailable;
        s32 diff=scene>high?scene-high:scene<low?scene-low:0;
        /* With Auto ISO the displayed speed may still be catching up.
         * Use its actual value if ready, otherwise only report clipping. */
        if (!iso) {
            u32 shown=HUD_AUTO_ISO;
            if (shown-100u<=25500u) {
                s32 sv=iso_sv(shown);
                if (sv<first) sv=first;
                if (sv>last) sv=last;
                diff=scene-high+sv-first;
            }
        }
        if(diff>5120) diff=5120;
        if(diff< -5120) diff= -5120;
        manual_meter=16+((diff*3+512-(diff<0))>>10);
        if (!preview_on) return target;
    } else manual_meter=0;
    if (wanted>high) wanted=high;
    if (wanted<low) wanted=low;
    s32 delta=target-wanted;
    if (delta>4096) delta=4096;
    if (delta< -4096) delta= -4096;
    preview_delta=delta;
    ++preview_frames;
    wanted=target-delta;
    /* Native feedback ignores ratios 91..109. Request the smallest stock
     * step (72/73 Q10) only outside a quiet band wider than half a step.
     * Keep the true setpoint in diagnostics and respect the four-stop cap. */
    s32 error=current-wanted;
    if (error>=56 && error<144 && delta<=4096-(144-error)) return current-144;
    if (error<=-56 && error> -152 && delta>=-4096+(152+error)) return current+152;
    return wanted;
unavailable:
#if LUT_TNCS == 59
    manual_lens_sample=0;
#endif
    manual_meter=0;
    return target;
}

/* Only r0 feeds the native ratio calculation; the following SUB and
 * double conversion at 18CD40 do not consume incoming condition flags. */
__asm__(
    ".text\n.balign 4\n.global preview_v\npreview_v:\n"
    "  push {r1-r3,r12,lr}\n"
    "  mrs r12,cpsr\n"
    "  push {r4,r5,r12}\n"  /* fifth argument: live Bv, before SUB at 3635CC */
    "  ldrsh r0,[r5]\n"
    "  mov r1,r6\n"
    "  mov r2,r7\n"
    "  add r3,sp,#32\n"
    "  bl preview_target\n"
    "  pop {r4,r5,r12}\n"
    "  msr cpsr_f,r12\n"
    "  pop {r1-r3,r12,lr}\n"
    "  ldr pc,=0x003635CC\n.ltorg\n"
);

void preview_install(void)
{
    preview_on=preview_ready=install_branch(preview_code,COUNT(preview_code),(u32)preview_v,0xEA000000);
}
#endif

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
    return PAGE_NOW == PHOTO_PAGE && !MOVIE && (sp_wait_ms || MEM32(0xC15147C8u)-1u>=3u) &&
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
    for (s32 left = timeout; ; ) {
        s32 slice=left<ES_SLICE_MS?left:ES_SLICE_MS;
#ifdef SP3_FAST
        /* Never round a short MF deadline up to a full ES slice. The first
         * real key/page event still wins; no spin loop and no fake events. */
        s32 remaining=(s32)budget-(timeout-left);
        if (remaining>0 && remaining<slice) slice=remaining;
#endif
        s32 rc = SCREEN_WAIT(id, bits, mode, events, slice);
        if (rc != ES_TIMEOUT || slice == left) return rc;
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
}

u32 es_refresh_install(void)
{
    static const struct word code[]={
        {0x288C4,0xEB0F23C0},{0x288CC,0xE58D4000},{0x288D0,0xEB0335AF},
        {0x288D8,0xE1B07000},{0x288F4,0xE3770032},{0x28930,0xE3A040A5},
        {0x289A0,0xE3A040A5},{0x12991C,0xC15147F8},{0x7DA90,0xC1406890},
        {ES_WAIT_SITE,0xEB05B436}
    };
    return install_branch(code,COUNT(code),(u32)es_screen_wait,0xEB000000);
}
