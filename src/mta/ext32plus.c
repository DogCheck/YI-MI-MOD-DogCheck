/* Chained extension module for author's Yi M1 3.2+ (firmware 3.2-f3, M1PLUS 149).
 *
 * Relocated BEFORE author's untouched "ADRP" AirDrop overlay:
 *   EXT_BASE = 0x01632600 (entry = 0xC1632604, preceded by "3-f3" magic)
 *   ADRP     = 0x01648000 (file offset hdr[7] = 0x6E000, size 0x559E4, sum==0)
 *
 * Optional software peaking is composed after the author's live-view UI.
 * Settings keep v149's native details and confirmations. On TNCS V59 the
 * 0x32 list backs page 2 of the Settings tab, with switches on page 3.
 */
#include <stdint.h>
#include "../module/mod.h"
#include "mta_dev.h"
#include "mta_ui.h"
#include "mta_wifi.h"
#ifdef SHARE_END
#include "share_picker.h"
#endif
#ifdef LUT_PAGE
#include <hud_zh_font.h>
#else
#include "ext_zh_font.h"
#endif
#include "soft_peak.h"
#ifdef LUT_PAGE
#include "lut_profile.h"
extern void preview_install(void);
extern void lut_load_bank(void);
extern void lut_tick(void);
extern int lut_input(const u32 *,int,int);
extern volatile u32 hud_down;
#pragma clang attribute push(__attribute__((noinline)), apply_to=function)
#endif
#ifndef LUT_COLD
#define LUT_COLD
#endif

extern void shutter_install(void);   /* shutter.c: still exposure limits */
extern u32 meter_fast_install(void); /* P live-view AE confirmation only */
extern u32 es_refresh_install(void); /* early wake on a new live-view shutter */

#define EXT_BASE        0x01632600u
#ifdef BSS
#define EXT_BSS         BSS
#else
#define EXT_BSS         0x4169DC00u
#endif
#ifdef BSS_SIZE
#define EXT_BSS_SIZE    BSS_SIZE
#else
#define EXT_BSS_SIZE    0x2400u
#endif

#define PAGE_SETTINGS       0x0B00u   /* 全部设置 (6-tab Settings screen on Plane 3) */
#define PAGE_PLAYBACK       0x4004u   /* Playback screen (author AirDrop swipe-up entry) */
#define SUB_BASIC_SETTINGS  0x32u     /* Parent of the four native detail pages */
#define SUB_CONN_SETTINGS   0x48u     /* 设置 -> 视频/连接 -> 连接设置 */
#define GLOBAL_MSG_PTR      0xC09BBFD0u
#define AUTHOR_OSD_PLANE    MEM32(0x416D6ACCu)
#define AUTHOR_OSD_FB       MEM32(0x416D6AD0u)
#define AUTHOR_MENU_SUB     MEM32(0x416D5B40u)
#define AUTHOR_MENU_TAB     (MEM32(0x416D6B24u) & 7u)

typedef void (*fn_osd_flush_t)(u32 zero, u32 mask);
typedef void (*fn_osd_show_t)(u32 plane, u32 mode);
typedef u32  (*fn_plane_word_t)(u32 plane);
typedef void (*fn_void_t)(void);
typedef u32  (*fn_u32_void_t)(void);
typedef u32  (*fn_global_msg_t)(u32 ctx, const u32 *msg);
typedef void (*fn_pb_name_t)(char *out, int idx);
typedef void (*fn_airdrop_t)(u32 arg);

#define FW_OSD_FLUSH(z, m)      ((fn_osd_flush_t)0x0004B5B8u)((z), (m))
#define AUTHOR_PB_OSD_PREP()    ((fn_void_t)0x015E75ACu)()
#define FW_OSD_PLANE_SHOW(p, m) ((fn_osd_show_t)0x0014D730u)((p), (m))
#define FW_PLANE_WORD(p)        ((fn_plane_word_t)0x00051E28u)((p))
#define AUTHOR_DRAW_0B00_FULL() ((fn_void_t)0x015ED2D1u)()
#define AUTHOR_NEW_UI_ON()      (((fn_u32_void_t)0x015F8798u)())
#define FW_PLAYBACK_NAME        ((fn_pb_name_t)0x0015FB60u)
#define AUTHOR_AIRDROP_OPEN     ((fn_airdrop_t)0x015F7875u)
#define AUTHOR_4004_ENTER       ((fn_void_t)0x015F781Du)
#define AUTHOR_4004_DRAW        ((fn_airdrop_t)0x015F7875u)
#define AUTHOR_4004_MSG         ((void (*)(u32, const u32 *))0x015F78F9u)
#define AUTHOR_4004_EXIT        ((fn_void_t)0x015F7989u)
#define AUTHOR_PAGE_SWITCH      ((void (*)(u32, u32))0x0160B500u)
#define AUTHOR_TOUCH_UP_ACK     ((fn_void_t)0x0160B510u)
#define C_TRANS                 0x18u

#define BL_OP           0xEB000000u
#define B_OP            0xEA000000u
#define OLD_WIFI_STOP   0xE92D4003u   /* push {r0, r1, lr} at 0x001639EC */
#define OLD_USB         0xEB0924F3u
#define OLD_USB_SEL     0xE5D3000Cu   /* ldrb r0, [r3, #0xc] at 0x000B1958 */
#define OLD_USB_PLUG    0xE92D4010u   /* push {r4, lr} at 0x000B1C40 */
#define OLD_USB_UNPLUG  0xE92D4010u   /* push {r4, lr} at 0x000B1CC8 */
#define OLD_USB_UI      0xE92D4013u   /* push {r0, r1, r4, lr} at 0x00150AAC */
#define OLD_1D00_OPEN   0xE92D4070u   /* push {r4, r5, r6, lr} at 0x001862D4 */
#define OLD_PGSW        0xE92D40F0u   /* push {r4, r5, r6, r7, lr} at 0x0014930C */
#define OLD_1D00_WSESS  0xEBFF71C7u   /* bl #0x162624 at 0x00185F00 */
#define OLD_WIFI_USB_CMP   0xE3510001u /* cmp r1, #1 at 0x000AAEF8 */
#define NEW_WIFI_USB_CMP   0xE3510063u /* cmp r1, #99 (allow Wi-Fi toggle while USB active) */
#define OLD_VBUS_REBOOT    0x1A00000Du /* bne #0x2add4 at 0x0002AD98 */
#define NEW_VBUS_REBOOT    0xEA00000Du /* b #0x2add4 (block VBUS-loss reboot when 0xC14C76D7==1) */
#define OLD_USBTASK_REBOOT 0xEB01C445u /* bl #0x125d1c at 0x000B4C00 */
#define NEW_USBTASK_REBOOT 0xEA00000Cu /* b #0xb4c38 (skip 0x14000002 + dd744(6) + aaec4(1) reboot) */
#define OLD_TOUCH_USB      0x01D100D0u /* ldrsbeq r0, [r1] (0xC14C76D7) at 0x000267B0 & 0x000267DC */
#define NEW_TOUCH_USB      0x03A00000u /* moveq r0, #0 (keep touch enabled while USB active) */
#define OLD_LV_1D02_A      0x0A000015u /* beq #0x129194 at 0x00129138 */
#define NEW_LV_1D02_A      0xEA000015u /* b #0x129194 (never draw Live View 0x1D02 USB banner) */
#define OLD_LV_1D02_B      0xE3540000u /* cmp r4, #0 at 0x00128E38 */
#define NEW_LV_1D02_B      0xEA000005u /* b #0x128e54 (skip Live View 0x1D02 write) */
#define OLD_UVC_EP0_GET 0xEBFFFFB1u   /* bl #0x30b824 at 0x0030B958 */
#define OLD_UVC_EP0_SET 0xEBFFFFA5u   /* bl #0x30b824 at 0x0030B988 */
#define OLD_USB_SETUP   0xEB0002A3u   /* bl #0x2ecd00 at 0x002EC26C */
#define OLD_UVC_TX      0xEB0BD008u   /* bl #0x309dfc at 0x00015DD4 */
#define OLD_EP0_OUT_ACK 0x05810000u   /* streq r0, [r1] at 0x002ED74C (premature 0x21000120|=1) */
#define OLD_UVC_FRM_W   0xF0014000u   /* VS_FRAME_MJPEG 320x240 at 0x0085D94C */
#define OLD_UVC_CFG_BL  0xEB003350u   /* bl #0x30bbf0 at 0x002FEEA8 */
#define OLD_UVC_PID     0x0000012Eu   /* USB PID literal at 0x000B4DB0 (modes > 4) */
#define NEW_UVC_PID     0x0000012Fu   /* Fresh PID so Windows displays YI-M1 immediately */
#define OLD_UVC_TBL0    0x00030002u   /* UVC format/frame table at 0x0054B188 */
#define OLD_EP_WAIT_MSK 0xE38010D0u   /* orr r1, r0, #0xd0 at 0x002ED2C0 (includes EP0 SETUP 0x80!) */
#define NEW_EP_WAIT_MSK 0xE3801050u   /* orr r1, r0, #0x50 (drop 0x80; keep 0x40 abort + 0x10 disconn) */
#define ARM_NOP         0xE1A00000u
#define OLD_WEB         0xE5940008u

#define SCREEN_W        720
#define SCREEN_H        480
#define OSD_PLANE_MENU  3u

/* Exact author 0x0B00 sub-menu geometry (verified from 0x015EA1C6..0x015EA29A) */
#define PANE_X          176
#define ENTRY_PANE_W    520                 /* x=176..695 (native rows 0..3) */
#define ENTRY_RIGHT     (PANE_X + ENTRY_PANE_W)
#define OPEN_PANE_W     (SCREEN_W - PANE_X) /* 544: x=176..719 covers far-right edge cleanly */
#define OPEN_RIGHT      SCREEN_W
#define HDR_H           60
#define ROW_H           70
#define TEXT_X          204                 /* 0xCC */
#define ENTRY_DIV_W     492                 /* 204 + 492 = 696 */
#define OPEN_DIV_W      (SCREEN_W - TEXT_X) /* 516: 204 + 516 = 720 */

/* Rows below the four native items */
#define BTN_X           PANE_X
#define BTN_Y           (HDR_H + 4 * ROW_H) /* 340 */
#define BTN_W           ENTRY_PANE_W        /* 520 */
#define BTN_H           ROW_H               /* 70 */

/* Author's exact 0x0B00 8-bit CLUT palette indices on OSD Plane 3 */
#define C_BG_RIGHT      0x16u   /* Dark charcoal right list background */
#define C_HDR_BG        0x35u   /* Sub-menu header bar background (0x015EA094) */
#define C_DIV_SUB       0x30u   /* Sub-menu 2px row divider (0x015EA286) */
#define C_LINE          0x97u   /* Vertical left border (0x015ED324) */

/* Author's exact 3-level CLUT anti-aliasing ramps (0x0160D4D2..0x0160ECF4) */
static const u8 k_ramp_white[3] = {0xB9u, 0xD0u, 0xDBu};
static const u8 k_ramp_amber[3] = {0xE1u, 0xE2u, 0xE3u};
static const u8 k_ramp_grey[3]  = {0x35u, 0xA1u, 0xBBu};

extern s32 whole_file(char *path, const void *data, u32 n);
extern void author_tick_v(void);
extern void ext_begin(void);
extern void ext_tick_v(void);
extern void ext_web_v(void);
extern void hdmi_route_v(void);
extern void hdmi_remove_v(void);
volatile u32 hdmi_live_session;
static volatile u32 hdmi_resolution;

/* Keep both TV standards in the EDID subset. The stock selector still
 * chooses timing, and handles an absent or incompatible sink unchanged. */
static u32 hdmi_choose(u32 caps,u32 arg,u32 region) {
    static const u16 masks[]={0,0x210,0x108};
    u32 n=hdmi_resolution;
    if(n<3 && (caps&masks[n])) caps&=masks[n];
    return ((u32 (*)(u32,u32,u32))0x34394u)(caps,arg,region);
}

#if LUT_TNCS == 59
/* Hotplug selects playback (19) before the monitor has resized. Track
 * only a negotiated 1080p session, through the matching disconnect. */
static volatile u32 hdmi_deadline;
static volatile u8 hdmi_full,hdmi_requested;
__attribute__((used)) static void hdmi_start(u32 attached) {
    hdmi_deadline=0;
    if(attached)hdmi_full=MEM16(0xc15719b4u)-25u<2;
    hdmi_live_session=attached;
    hdmi_requested=0;
    if(hdmi_full)hdmi_deadline=now_ms()+1500;
}
static void hdmi_refresh(u32 *stamp);
static void hdmi_poll(u32 t,int worker) {
    u32 end=hdmi_deadline,link=hdmi_live_session;
    if(!end)return;
    u32 mode=MEM16(0xc15719b4u),scene=MEM8(0xc150b2d8u);
    if((s32)(t-end)>=0 || MEM8(0xc150b2bcu)!=link ||
       (link ? (!dev_hdmi_live || mode-25u>1 || scene!=19) : (mode!=1 || scene!=4))) {
        if(!worker)hdmi_deadline=0;
        return;
    }
    u32 page=PAGE_NOW;
    if(!page || (page!=PHOTO_PAGE && MEM32(page)!=0x2100) || MOVIE ||
       !MEM8(0xc14c76d2u) || MEM32(0xc15147c8u)-1<3 || MEM32(0xc14098a0u) ||
       MEM32(0xc1514764u) || MEM32(0x853c9cu))return;
    /* Bank zero, YUV422: lines and pitch in 32-bit words. Never force
     * a display timing, read an intermediate buffer or touch UI planes. */
    u32 h=MEM32(0x30220044u),pitch=MEM32(0x30220048u);
    u32 full=h==1080 && pitch==720;
    if(!full && !(h==480 && pitch==360))return;
    if(full==link) {
        if(worker)return;
        hdmi_deadline=0;
        ((void (*)(u32,u32,u32,u32))0x3778cu)(mode,pitch*2,h,1);
    } else if(end-t<=1200) {
        /* With an unchanged mode dial 4391C skips monitor reconfiguration.
         * Ask its worker once for just the monitor pass (9AE98 bit 2). */
        if(worker)((void (*)(u32,u32))0x9a8ccu)(4,0);
        else if(!hdmi_requested) {
            hdmi_requested=1;
            file_job(hdmi_refresh,&end,4);
        }
    }
}
static void hdmi_refresh(u32 *stamp) {
    if(*stamp==hdmi_deadline)hdmi_poll(now_ms(),1);
}
static void hdmi_tick(u32 t) {
    if(hdmi_deadline)hdmi_poll(t,0);
}
#endif

/* All globals zero-initialized in .bss (no writable .data!) */
u32 g_orig_web;
static u32 g_orig_global_msg;
static u32 g_in_settings;
static u32 g_last_tab;
static u32 g_last_sub;
static u32 g_set_draw_countdown;
static u32 g_need_full_restore;
static u32 g_last_redraw_ms;
static u32 g_panel_open; /* 0: author, 1: connections, 2: peaking, 3: switches, 4: sounds */
#ifdef LUT_PAGE
void open_peak_settings(void) {
    AUTHOR_PAGE_SWITCH(0xC09BBF58u,PAGE_SETTINGS);
    g_panel_open=2;
    g_last_sub=AUTHOR_MENU_SUB;
}
#endif
static u32 g_down_in_ext;
static s32 g_down_x;
static s32 g_down_y;
static u32 g_drawn_mta_st;
static u32 g_drawn_devs;
static int g_drawn_wst;
static u32 g_last_ms;
static u32 g_cpu2_rc;
static u32 g_logged_tick;
#ifndef LUT_PAGE
static char g_blog[1024];
static u32 g_blen;
#endif

/* Playback (0x4004) swipe-up 2-way chooser state (all zero-initialized in .bss) */
static u32 g_pb_mode;      /* 0 none, 1 chooser, 2 phones, 3 AirDrop, 4 photos */
static u32 g_pb_mode_t0;
static u32 g_pb_last_pid;
#ifndef SHARE_END
static u32 g_pb_last_dev;
#endif
static u32 g_drawn_pct;
#ifdef SHARE_END
static u32 g_drawn_requested;
#endif
static u32 g_pb_airdrop_arg;
static u32 g_pb_down;
static s32 g_pb_down_x;
static s32 g_pb_down_y;
static volatile u8 *g_draw_fb;
static char g_pb_photo_path[64];
static char g_pb_photo_name[20];
void ext_4004_draw(u32 arg);

static volatile u32 pb_queued,menu_queued;
/* A queued callback reads current state. Recover if the page discarded it. */
static int queue_draw(volatile u32 *stamp,u32 now) {
    if(*stamp && now-*stamp<200u) return 0;
    *stamp=now;
    return 1;
}
static void request_pb_redraw(void) {
    if(!queue_draw(&pb_queued,now_ms())) return;
    u32 q[3];
    q[0] = (u32)ext_4004_draw;
    q[1] = 0xFu;
    q[2] = 0u;
    osd_request(q);
}

__asm__(
    ".section .text.entry, \"ax\"\n"
    ".word 0x33662D33\n"                  /* "3-f3" tag required at entry-4 by 3.2-f3 loader */
    ".global ext_entry\n"
    "ext_entry:\n"
    "  push {r4, lr}\n"
    "  ldr r0, =ext_entry - 4\n"
#ifdef LUT_PAGE
    "  ldr r1, =0x0164FEFF\n"           /* include fixed LUT record + gamma */
#else
    "  ldr r1, =ext_end - 1\n"
#endif
    "  ldr r3, =dcache_drop\n"
    "  mov lr, pc\n"
    "  bx r3\n"
#ifdef LUT_PAGE
#ifdef LUT_ISP_ONLY
    /* Fail before v149 can install any of its own branches. */
#ifdef LUT_TNCS
    "  ldr r3, =tncs_match\n"
#elif defined(LUT_ISP_MAIN)
    "  ldr r3, =isp13_match\n"
#else
    "  ldr r3, =isp_sync_match\n"
#endif
    "  mov lr, pc\n"
    "  bx r3\n"
    "  cmp r0, #0\n"
    "  popeq {r4, pc}\n"
#elif !defined(LUT_ISP_V1)
    /* Both images have the same loader tag. Check before v149 can apply
     * a saved film or install hooks into the wrong colour pipeline. */
#ifdef LUT_STOCK_RESTORE
    /* Enter via the low alias so calls to kernel/cache functions resolve
     * to their firmware addresses. Pass the saved f3 loader return PC. */
    "  ldr r0, [sp,#4]\n"
    "  ldr r3, =stock_isp_match\n"
    "  mov lr, pc\n"
    "  bx r3\n"
#else
    "  bl stock_isp_match\n"
#endif
    "  cmp r0, #0\n"
    "  popeq {r4, pc}\n"
#endif
    /* The v149 installer can immediately resolve a saved look. No stale
     * bank count or table address may be visible during this callback. */
    "  bl lut_bss_begin\n"
#endif
    "  ldr r3, =0xC15DA024\n"             /* Run author's 3.2+ entry first */
    "  mov lr, pc\n"
    "  bx r3\n"
    "  pop {r4, lr}\n"
    "  ldr r0, =ext_begin\n"
    "  bx r0\n"
    ".ltorg\n"
    ".text\n"
);

/* ----------------------------------------------------------- Boot log */
#ifdef LUT_PAGE
/* EXT.LOG already records the boot stages. Avoid a second writer on startup. */
#define blog_str(s) ((void)0)
#define blog_hex(v) ((void)0)
#define blog_nl() ((void)0)
#define blog_flush() ((void)0)
#else
LUT_COLD static void blog_ch(char c) {
    if (g_blen + 1u < sizeof(g_blog)) {
        g_blog[g_blen++] = c;
        g_blog[g_blen] = 0;
    }
}
LUT_COLD static void blog_str(const char *s) { while (*s) blog_ch(*s++); }
LUT_COLD static void blog_nl(void) { blog_ch('\r'); blog_ch('\n'); }
static void blog_hex(u32 v) {
    static const char HX[] = "0123456789ABCDEF";
    for (int i = 7; i >= 0; i--) blog_ch(HX[(v >> (i * 4)) & 0xFu]);
}
static void blog_flush(void) {
    if (g_blen > 0u) whole_file("\\EXTBOOT.LOG", g_blog, g_blen);
}

#endif
static u32 decode_branch_target(u32 at, u32 insn) {
    u32 op = insn >> 24;
    if (op != 0xEAu && op != 0xEBu) return 0u;
    int32_t imm = (int32_t)(insn << 8) >> 8;
    return at + 8u + ((u32)imm << 2);
}

static u32 encode_branch(u32 op, u32 at, u32 to) {
    return op | (((to - at - 8u) >> 2) & 0xFFFFFFu);
}

/* v149 prepare() passes word addresses. Keep its DMA interrupt stride. */
void ext_snd_pcm_buf(u32 start_q, u32 end_q, u32 step_q) {
    (void)start_q;
    (void)end_q;
    ((void (*)(u32, u32, u32))0x00400CE0u)(
        0x1D4B0000u >> 2, (0x1D4B0000u + 192000u) >> 2, step_q);
}

static int in_0b00_new_ui(void) {
    u32 paddr = PAGE_NOW;
    /* Do NOT gate on AUTHOR_OSD_PLANE == 3u: author overwrites it ~400 ms after entry! */
    return (paddr && MEM32(paddr) == PAGE_SETTINGS && AUTHOR_NEW_UI_ON() != 0u);
}

/* ----------------------------------------------------------- 8-bit OSD Plane 3 drawing */
static volatile u8 *menu_fb(void) {
    u32 pw = plane_word(OSD_PLANE_MENU);
    if (!pw) return 0;
    return (volatile u8 *)(VIEW + 4u * pw);
}

static volatile u8 *pb_fb(void) {
    u32 pw = FW_PLANE_WORD(1u);
    if (!pw) return 0;
    return (volatile u8 *)(VIEW + 4u * pw);
}

/* 720-byte stride preserves alignment from row to row. */
void osd_fill_rows(volatile u8 *p,u32 w,u32 h,u8 col) {
    u32 word=col*0x01010101u;
    u32 lead=(-(u32)p)&3u;
    if(lead>w) lead=w;
    for(;h;--h,p+=720) {
        u32 i=0;
        for(;i<lead;i++) p[i]=col;
        for(;i+16<=w;i+=16) {
            volatile u32 *q=(volatile u32 *)(p+i);
            q[0]=word;q[1]=word;q[2]=word;q[3]=word;
        }
        for(;i+4<=w;i+=4) *(volatile u32 *)(p+i)=word;
        for(;i<w;i++) p[i]=col;
    }
}
__attribute__((noinline)) static void ext_fill_rect(int x, int y, int w, int h, u8 col) {
    volatile u8 *fb = g_draw_fb ? g_draw_fb : menu_fb();
    if (!fb) return;
    if (x < 0) { w += x; x = 0; }
    if (y < 0) { h += y; y = 0; }
    if (x + w > SCREEN_W) w = SCREEN_W - x;
    if (y + h > SCREEN_H) h = SCREEN_H - y;
    if(w>0 && h>0) osd_fill_rows(fb+y*SCREEN_W+x,w,h,col);
}

static u32 next_utf8_cp(const char **pp) {
    const u8 *s = (const u8 *)(*pp);
    u8 c = s[0];
    if (!c) return 0u;
    if (c < 0x80u) {
        *pp += 1;
        if (c >= 'a' && c <= 'z') c = (u8)(c - 'a' + 'A');
        return (u32)c;
    }
    if ((c & 0xE0u) == 0xC0u && (s[1] & 0xC0u) == 0x80u) {
        *pp += 2;
        return ((u32)(c & 0x1Fu) << 6) | (u32)(s[1] & 0x3Fu);
    }
    if ((c & 0xF0u) == 0xE0u && (s[1] & 0xC0u) == 0x80u && (s[2] & 0xC0u) == 0x80u) {
        *pp += 3;
        return ((u32)(c & 0x0Fu) << 12) | ((u32)(s[1] & 0x3Fu) << 6) | (u32)(s[2] & 0x3Fu);
    }
    *pp += 1;
    return (u32)'?';
}

static const struct zh_glyph *find_glyph(u32 cp) {
#ifdef LUT_PAGE
    if(cp-32u<59u) return &k_zh_glyphs[cp-32u];
#endif
    int lo = 0, hi = (int)ZH_GLYPH_COUNT - 1;
    while (lo <= hi) {
        int mid = (lo + hi) >> 1;
        u32 mcp = k_zh_glyphs[mid].cp;
        if (mcp == cp) return &k_zh_glyphs[mid];
        if (mcp < cp) lo = mid + 1;
        else hi = mid - 1;
    }
    return 0;
}

static const u8 *glyph_data(u32 off) {
#ifdef LUT_PAGE
    if(off<HUD_FONT_SPLIT) return (const u8 *)0x15f9840u+off;
    off-=HUD_FONT_SPLIT;
#endif
    return k_zh_bits+off;
}
#ifdef LUT_PAGE
void hud_text(int x,int y,const char *s,int end,int scale) {
    volatile u8 *fb=(volatile u8 *)0x43218000u;
    /* Scale 0 selects the 5:4 x 4:3 readout font, independent of position. */
    int big=!scale;
    if(big) scale=1;
    for(int n=0;n<12 && s[n];n++) {
        const struct zh_glyph *g=find_glyph(s[n]);
        if(!g || x+g->w*scale+(big?g->w/4:0)>=end) break;
        const u8 *bits=glyph_data(g->off);
        int h=big?(g->h*4+2)/3:g->h,w=big?(g->w*5+3)/4:g->w;
        for(int r=0;r<h;r++) {
            int py=y+(g->yoff+r)*scale+(big?g->yoff/3-4:0);
            if((u32)(py-1)>=478) continue;
            int row=(big?r*3/4:r)*g->w, next=0;
            for(int c=0;c<w;c++) {
                int k=row+(big?c*4/5:c),px=x+c*scale;
                if(!((bits[k>>3]>>(k&7))&1) || (u32)(px-1)>=717) continue;
                volatile u8 *p=fb+py*720+px;
                if(scale==1) {
                    /* Consecutive strokes share three of four outline columns. */
                    for(int dx=next>px-1?next-px:-1;dx<=2;dx++)
                        for(int dy=-720;dy<=720;dy+=720)
                            if(p[dy+dx]==0x18) p[dy+dx]=0x16;
                    next=px+3;
                } else p[720]=p[721]=0xdb;
                p[0]=p[1]=0xdb;
            }
        }
        x+=g->adv*scale+1+(big?g->adv/4:0);
    }
}
/* Unlike menu text, hud_text adds a pixel of spacing and draws a bold
 * trailing column. Centre the ink, not the final glyph's advance. */
void hud_center(int left,int y,const char *s,int end,int scale) {
    int pen=0,w=0;
    for(int i=0;i<12 && s[i];i++) {
        const struct zh_glyph *g=find_glyph(s[i]);
        if(!g) break;
        w=pen+(scale?(g->w-1)*scale+2:(g->w*5+3)/4+1);
        pen+=scale?g->adv*scale+1:g->adv+1+g->adv/4;
    }
    hud_text(left+(end-left>w?(end-left-w)/2:0),y,s,end,scale);
}
#endif
static int ext_measure_utf8(const char *s) {
    int w = 0;
    const char *p = s;
    u32 cp;
    while (p && (cp = next_utf8_cp(&p)) != 0u) {
        const struct zh_glyph *g = find_glyph(cp);
        if (!g) g = find_glyph((u32)'?');
        w += g ? (int)g->adv : 8;
    }
    return w;
}

static void draw_utf8_on(volatile u8 *fb, int x, int y_top, const char *s, const u8 ramp[3], int max_x) {
    if (!fb || !s) return;
    const char *p = s;
    int cx = x;
    u32 cp;
    while ((cp = next_utf8_cp(&p)) != 0u) {
        const struct zh_glyph *g = find_glyph(cp);
        if (!g) g = find_glyph((u32)'?');
        if (!g) continue;
        if (cx + (int)g->adv > max_x) break;
        if (g->w && g->h) {
            const u8 *bp = glyph_data(g->off);
            u32 bit_i = 0u;
            for (int r = 0; r < (int)g->h; r++) {
                int py = y_top + (int)g->yoff + r;
                if (py >= 0 && py < SCREEN_H) {
                    volatile u8 *dst = fb + py * SCREEN_W + cx;
                    for (int c = 0; c < (int)g->w; c++) {
#ifdef LUT_PAGE
                        u8 v = ((bp[bit_i>>3]>>(bit_i&7))&1)*3;
#else
                        u8 v = (u8)((bp[bit_i >> 2] >> ((bit_i & 3u) << 1)) & 3u);
#endif
                        if (v && cx + c >= 0 && cx + c < max_x)
                            dst[c] = ramp[v - 1u];
                        bit_i++;
                    }
                } else {
                    bit_i += (u32)g->w;
                }
            }
        }
        cx += (int)g->adv;
    }
}

static void ext_draw_utf8(int x, int y_top, const char *s, const u8 ramp[3], int max_x) {
    draw_utf8_on(g_draw_fb ? g_draw_fb : menu_fb(), x, y_top, s, ramp, max_x);
}

#ifdef LUT_PAGE
void hud_label(volatile u8 *fb,int x,int y,const char *s,int end) {
    draw_utf8_on(fb,x,y,s,k_ramp_white,end);
}
#endif

static void draw_row(int row, const char *left, const char *right, const u8 rramp[3]) {
    int y = HDR_H + row * ROW_H;
    int ty = y + (ROW_H - ZH_LINE_H) / 2;
    ext_draw_utf8(TEXT_X, ty, left, k_ramp_white, OPEN_RIGHT - 24);
    if (right && right[0]) {
        int rw = ext_measure_utf8(right);
        int rx = OPEN_RIGHT - 24 - rw;
        if (rx < PANE_X + 200) rx = PANE_X + 200;
        ext_draw_utf8(rx, ty, right, rramp, OPEN_RIGHT - 16);
    }
    ext_fill_rect(TEXT_X, y + ROW_H - 2, OPEN_DIV_W, 2, C_DIV_SUB);
}

#if LUT_TNCS != 59
static void draw_settings_entry(void) {
#ifdef LUT_PAGE
    ext_fill_rect(560, 2, ENTRY_RIGHT-560, HDR_H-4, C_HDR_BG);
    ext_draw_utf8(598, 17, "1/2  >", k_ramp_amber, ENTRY_RIGHT);
#endif
    ext_fill_rect(BTN_X, BTN_Y, BTN_W, 2 * BTN_H, C_BG_RIGHT);
    ext_fill_rect(BTN_X, BTN_Y, 2, 2 * BTN_H, C_LINE);
    draw_row(4, "扩展功能 (USB/HDMI)", ">    ", k_ramp_amber);
    draw_row(5, "软件峰值", sp_on ? "开启  >    " : "关闭  >    ", k_ramp_amber);
}
#endif

#if LUT_TNCS == 59
volatile u32 assist_on;
/* S1 and S2 are independent switches. Only S1 alone owns the lamp. */
static volatile u32 assist_keys;
static void assist_key(u32 key) {
    u32 old=assist_keys, bit=1u << (key>>1);
    u32 next=!assist_on ? 0 : (key&1) ? old&~bit : old|bit;
    assist_keys=next;
    if ((old==1)!=(next==1)) ((void (*)(u32))0x8b74cu)(next==1);
}

void assist_toggle(void) {
    assist_on = !assist_on;
    if (!assist_on) assist_key(1);
}

/* AF normally extinguishes the lamp when focus locks. Keep the native
 * controller, including its hardware checks, on both paths. */
static u32 assist_gate(u32 on) {
    u32 keys=assist_keys;
    return ((u32 (*)(u32))0x11aff0u)(keys ? keys==1 : on);
}

/* Format, delete-all and restore defaults share v149's timestamp and 1024 ms
 * counter. Only a fresh press in the current dialog may arm a confirmation. */
#define CARD_ACTION   MEM32(0x416d6bccu)
#define CARD_STAMP    MEM32(0x416d6bb4u)
#define CARD_PROGRESS MEM32(0x416d6b10u)
#define CARD_BUSY     MEM32(0x416d5b90u)
static volatile u32 card_hold;

static int card_dialog(u32 action) {
    u32 page=PAGE_NOW;
    return action-0x44u<=2u && MEM32(0x416d6b18u)==action &&
           page && MEM32(page)==PAGE_SETTINGS;
}

/* The v149 background poll uses the same word as a flag outside settings.
 * Reading or clearing it during confirmation resets the hold every 100 ms.
 * Let only the original GUI timer own it while one of these dialogs is open. */
u32 card_idle(u32 now) {
    if (card_dialog(CARD_ACTION)) return 0;
    card_hold=0;
    return ((u32 (*)(u32))0x15f07d9u)(now);
}

u32 card_msg(const u32 *msg) {
    u32 id=msg[2], action=CARD_ACTION;
    if (!card_dialog(action)) {
        card_hold=0;
        return 0;
    }
    if (CARD_BUSY) {
        card_hold=0;
    } else {
        if (id==0x400d0u) {
            CARD_STAMP=CARD_PROGRESS=0;
            card_hold=action;
        }
        if (card_hold!=action || id==0x400d1u || id==0x400d2u ||
            MEM8(0xc1469c5au)!=1 ||
            MEM16(0xc1469c4eu)-204u>=480u || MEM16(0xc1469c50u)-204u>=104u ||
            MEM32(0x416d6e5cu)>1) {
            card_hold=CARD_STAMP=CARD_PROGRESS=0;
            if (id==0x400d0u || id==0x400d2u) return 0;
        }
    }
    /* Keep each action's native checks, timing cap, commit and busy handling. */
    u32 before=CARD_PROGRESS;
    u32 ret=((u32 (*)(const u32 *))0x15ecdf9u)(msg);
    if (!CARD_STAMP || CARD_PROGRESS<before) {
        card_hold=0;
        if (!CARD_BUSY) CARD_STAMP=CARD_PROGRESS=0;
    }
    return ret;
}

#endif

static void settings_switch(int on, int cy) {
    for(int y=-18;y<=18;y++) {
        int r=18;
        while(r*r+y*y>324) r--;
        ext_fill_rect(635-r,cy+y,42+2*r,1,on?0x9e:0x57);
        if(y>=-14 && y<=14) {
            while(r*r+y*y>196) r--;
            ext_fill_rect((on?677:635)-r,cy+y,2*r+1,1,0xdb);
        }
    }
}

static void draw_peak_pane(void) {
    static const char *const names[] = {"绿色", "黄色", "蓝色", "红色", "白色"};
    ext_draw_utf8(TEXT_X, 17, "<  软件峰值", k_ramp_white, 696);
    draw_row(0, "软件峰值", sp_ready ? 0 : "---", k_ramp_amber);
    if(sp_ready) settings_switch(sp_on,94);
    draw_row(1, "颜色", names[sp_color], k_ramp_white);
    draw_row(3, "灵敏度", "1  -  5", k_ramp_grey);
    for (u32 i = 0; i < 5; ++i) {
        int x = TEXT_X + i*100;
        ext_fill_rect(x, 212, 88, 38, sp_ink[i]);
        if (i == sp_color) ext_fill_rect(x, 255, 88, 4, 0xDB);
        u32 sel = i == sp_level;
        ext_fill_rect(x, 350, 88, 48, sel ? 0xE1 : C_HDR_BG);
        char digit[] = {(char)('1'+i), 0};
        ext_draw_utf8(x+38, 361, digit, sel ? k_ramp_amber : k_ramp_white, OPEN_RIGHT);
    }
    u32 focus = sp_focus();
    draw_row(5, "< 返回", focus == 2u ? "先关闭原厂峰值" : focus ? "选择 MF" : "MF", k_ramp_amber);
}

static void draw_conn_wifi_row(void) {
    int wst = m1_wifi_state();
    g_drawn_wst = wst;
    int y = 410;
    int ty = y + (ROW_H - ZH_LINE_H) / 2;
    const char *lbl = (wst == 2) ? "WI-FI 开启" :
                      (wst == 1) ? "WI-FI 连接中" : "WI-FI 关闭";
    ext_fill_rect(PANE_X, y, ENTRY_PANE_W, ROW_H, C_BG_RIGHT);
    ext_fill_rect(PANE_X, y, 2, ROW_H, C_LINE);
    ext_fill_rect(TEXT_X, y, ENTRY_DIV_W, 2, C_DIV_SUB);
    ext_draw_utf8(TEXT_X, ty, lbl, (wst > 0) ? k_ramp_amber : k_ramp_grey, ENTRY_RIGHT - 90);
    if (wst > 0) {
        int rw = ext_measure_utf8("关闭 >");
        ext_draw_utf8(ENTRY_RIGHT - 20 - rw, ty, "关闭 >", k_ramp_amber, ENTRY_RIGHT - 8);
    } else {
        int rw = ext_measure_utf8("---");
        ext_draw_utf8(ENTRY_RIGHT - 20 - rw, ty, "---", k_ramp_grey, ENTRY_RIGHT - 8);
    }
}

#if LUT_TNCS == 59
#include "sound_menu.inc"
#endif
static void draw_settings_pane(void) {
    int wst = m1_wifi_state();
    g_drawn_wst = wst;

    /* Full-width right pane x=176..719: seamless header (60px) + 6 rows (70px) = 480px */
    ext_fill_rect(PANE_X, 0, OPEN_PANE_W, SCREEN_H, C_BG_RIGHT);
    ext_fill_rect(PANE_X, 0, OPEN_PANE_W, HDR_H, C_HDR_BG);
    ext_fill_rect(PANE_X, 0, 2, SCREEN_H, C_LINE);
    if (g_panel_open == 2u) { draw_peak_pane(); return; }
#if LUT_TNCS == 59
    if (g_panel_open == 4u) { sound_pane(); return; }
#endif
#if defined(LUT_PAGE) && LUT_TNCS != 59
    if (g_panel_open == 3u) {
        ext_draw_utf8(TEXT_X, 17, "<  基础设置", k_ramp_white, 560);
        ext_draw_utf8(598, 17, "2/2", k_ramp_amber, ENTRY_RIGHT);
        draw_row(0, "实时预览", preview_ready ? 0 : "---", k_ramp_amber);
        if (preview_ready) settings_switch(preview_on,94);
        draw_row(5, "< 返回", 0, k_ramp_white);
        return;
    }
#endif
    ext_draw_utf8(TEXT_X, (HDR_H - ZH_LINE_H) / 2, "<  扩展功能", k_ramp_white, OPEN_RIGHT - 24);

    /* Row 0: USB MODE */
    const char *u_val = (dev_usb_mode == 1u) ? "电脑摄像头" :
                        (dev_usb_mode == 2u) ? "PTP 调试" :
                        (dev_usb_mode == 3u) ? "USB 调试" : "U盘存储";
    draw_row(0, "USB 模式", u_val, k_ramp_amber);

    /* Row 1: HDMI LIVE */
    draw_row(1, "HDMI 实时画面", dev_hdmi_live ? "开启" : "关闭", k_ramp_amber);

    draw_row(2, "HDMI 分辨率", hdmi_resolution==1 ? "1080P" :
             hdmi_resolution==2 ? "720P" : "自动", k_ramp_amber);

    /* Row 5: BACK + live Wi-Fi status / 1-tap OFF */
    const char *w_val = (wst == 2) ? "WI-FI 开启 [关闭]" :
                        (wst == 1) ? "WI-FI 连接中 [关闭]" : "WI-FI 关闭";
    draw_row(5, "< 返回", w_val, (wst > 0) ? k_ramp_amber : k_ramp_grey);
}

#if LUT_TNCS == 59
#include "ratio_menu.inc"
#include "settings_menu.inc"
#include "play_album.inc"
#endif
static void ext_osd_draw_cb(u32 arg) {
    menu_queued=0;
    (void)arg;
    if (!in_0b00_new_ui()) {
        g_need_full_restore = 0u;
        return;
    }
#if LUT_TNCS == 59
    if(ratio_page()) {
        ratio_draw(menu_fb());FW_OSD_FLUSH(0,4);return;
    }
    if(!g_panel_open && !g_need_full_restore && settings_list(AUTHOR_MENU_TAB,AUTHOR_MENU_SUB)) {
        if(!MENU_MOVING && menu_fb()) {
            settings_indicators(AUTHOR_MENU_SUB);FW_OSD_FLUSH(0,4);
        }
        return;
    }
#endif
    if (g_need_full_restore && !g_panel_open) {
        g_need_full_restore = 0u;
        volatile u8 *fb = menu_fb();
        if (fb) {
            AUTHOR_OSD_PLANE = OSD_PLANE_MENU;
            AUTHOR_OSD_FB = (u32)fb;
        }
        AUTHOR_DRAW_0B00_FULL();
#if LUT_TNCS != 59
        if (AUTHOR_MENU_SUB == SUB_BASIC_SETTINGS)
            draw_settings_entry();
#endif
        if (AUTHOR_MENU_SUB == SUB_CONN_SETTINGS)
            draw_conn_wifi_row();
        FW_OSD_FLUSH(0u, 4u);
        return;
    }
    if (g_panel_open) {
        g_need_full_restore = 0u;
        draw_settings_pane();
        FW_OSD_FLUSH(0u, 4u);
#if LUT_TNCS != 59
    } else if (AUTHOR_MENU_SUB == SUB_BASIC_SETTINGS) {
        draw_settings_entry();
        FW_OSD_FLUSH(0u, 4u);
#endif
    } else if (AUTHOR_MENU_SUB == SUB_CONN_SETTINGS) {
        draw_conn_wifi_row();
        FW_OSD_FLUSH(0u, 4u);
    }
}

static void request_redraw(void) {
    u32 now=now_ms();
    if(!queue_draw(&menu_queued,now)) return;
    g_last_redraw_ms = now;
    u32 q[3];
    q[0] = (u32)ext_osd_draw_cb;
    q[1] = 0xFu;
    q[2] = 0u;
    osd_request(q);
}

/* ----------------------------------------------------------- Settings (0x0B00) global msg hook */
static int ext_read_touch_xy(const u32 *msg, int *ox, int *oy) {
    if (!msg || !msg[3] || (msg[3]&3)) return 0;
    const u32 *outer = (const u32 *)msg[3];
    const u32 *inner = (const u32 *)outer[1];
    if (!inner || ((u32)inner&3)) return 0;
    u32 xy = inner[1];
    *ox = (int)(s16)(xy & 0xFFFFu);
    *oy = (int)((s32)xy >> 16);
    return 1;
}

static int in_btn(int x, int y) {
#if LUT_TNCS == 59
    return x>=PANE_X && x<ENTRY_RIGHT && (u32)y<SCREEN_H &&
           (AUTHOR_MENU_SUB==SUB_MEDIA ? settings_row(y)<MEDIA_ROWS :
            AUTHOR_MENU_SUB==SUB_BACKUP || (AUTHOR_MENU_SUB ? settings_row(y)>=4 : y>=400));
#else
#ifdef LUT_PAGE
    if (x >= 560 && x < SCREEN_W && (u32)y < HDR_H) return 1;
#endif
    return (x >= BTN_X && x < BTN_X + BTN_W && y >= BTN_Y && y < SCREEN_H);
#endif
}

static void close_pane_and_restore(void) {
    g_panel_open = 0u;
    g_need_full_restore = 1u;
    request_redraw();
}

static void open_settings_pane(u32 panel) {
    g_panel_open = panel;
    request_redraw();
}

#if LUT_TNCS == 59
static void settings_step(int forward) {
    /* Gesture-only input: no interactive drag was started by v149. */
    ((fn_void_t)0x14b544u)();
    ((void (*)(u32))0x15f37b8u)(0);
    u32 sub=AUTHOR_MENU_SUB;
    if(!forward || sub!=SUB_MEDIA) {
        int prev=!sub && !forward;
        ((void (*)(u32,u32))0x15edac5u)(prev?4:5,prev?0:adjacent(sub,forward));
    }
}
#endif

static void handle_settings_click(int x, int y) {
    if (!g_panel_open) {
#if LUT_TNCS == 59
        if(!AUTHOR_MENU_SUB)open_settings_pane(1);
        else if(AUTHOR_MENU_SUB==SUB_BACKUP) {
            backup_tap(settings_row(y));request_redraw();
        } else if(AUTHOR_MENU_SUB==SUB_MEDIA) {
            if(backup_busy())return;
            backup_state=IDLE;
            open_settings_pane(4);
        }
        else if(settings_row(y)==4)open_settings_pane(2);
        else if(settings_row(y)==6) {assist_toggle();request_redraw();}
        else if(preview_ready) {preview_on=!preview_on;preview_delta=0;request_redraw();}
#else
        if (in_btn(x, y)) open_settings_pane(y < HDR_H ? 3u : y < BTN_Y + BTN_H ? 1u : 2u);
#endif
        return;
    }

    if (x < PANE_X || x >= OPEN_RIGHT || y < 0 || y >= SCREEN_H) return;
    if (y < HDR_H) {
        close_pane_and_restore();
        return;
    }
    int row = (y - HDR_H) / ROW_H;
#if LUT_TNCS == 59
    if(g_panel_open==4) {
        if(row==5)close_pane_and_restore();
        else if(row<4 && !settings_busy()) {
            u32 shift=row&2, bits=sound_options;
            u32 mode=(((bits>>shift)&3)+1)%3;
            options_set((bits&~(3u<<shift))|(mode<<shift));
            request_redraw();
        }
        return;
    }
#endif
#if defined(LUT_PAGE) && LUT_TNCS != 59
    if (g_panel_open == 3u) {
        if (row == 5) close_pane_and_restore();
        if (row == 0 && preview_ready) {
            preview_on = !preview_on;
            preview_delta = 0;
            request_redraw();
        }
        return;
    }
#endif
    if (g_panel_open == 2u) {
        if (row == 0 && sp_ready) {
            sp_on = !sp_on;
        }
        else if (row == 5) { close_pane_and_restore(); return; }
        else if (x >= TEXT_X && x < TEXT_X+500 && (row == 2 || row == 4)) {
            u32 i = (u32)(x-TEXT_X) / 100u;
            if (row == 2) sp_color = i;
            else sp_level = i;
        } else return;
        request_redraw();
        return;
    }
    if (row == 0) {
        dev_usb_mode = (dev_usb_mode + 1u) % 4u;
        dev_apply_usb_mode();
        request_redraw();
    } else if (row == 1) {
        dev_hdmi_live = dev_hdmi_live ? 0u : 1u;
        request_redraw();
    } else if (row == 2) {
        hdmi_resolution=(hdmi_resolution+1)%3;
        request_redraw();
    } else if (row == 5) {
        if (x >= 440 && m1_wifi_state() > 0) {
            dev_wifi_force_stop();
            request_redraw();
            return;
        }
        close_pane_and_restore();
    }
}

static void read_current_playback_photo(void) {
    char fraw[8], nraw[20];
    for (int i = 0; i < 8; i++) fraw[i] = ((volatile const char *)0xC14038D4u)[i];
    for (int i = 0; i < 20; i++) nraw[i] = 0;
    FW_PLAYBACK_NAME(nraw, -1);

    int np = 0;
    for (int i = 0; i < 12 && nraw[i] && nraw[i] != ' '; i++)
        g_pb_photo_name[np++] = nraw[i];
    g_pb_photo_name[np] = 0;

    int p = 0;
    const char *pfx = "\\DCIM\\";
    while (*pfx) g_pb_photo_path[p++] = *pfx++;
    for (int i = 0; i < 8 && fraw[i] && fraw[i] != ' ' && p + 2 < (int)sizeof(g_pb_photo_path); i++)
        g_pb_photo_path[p++] = fraw[i];
    if (p + 1 < (int)sizeof(g_pb_photo_path)) g_pb_photo_path[p++] = '\\';
    for (int i = 0; i < np && p + 1 < (int)sizeof(g_pb_photo_path); i++)
        g_pb_photo_path[p++] = g_pb_photo_name[i];
    g_pb_photo_path[p] = 0;
}

static void clear_pb_overlay(void) {
    FW_OSD_FLUSH(1u, 0xFu);
    g_draw_fb = pb_fb();
    if (g_draw_fb) ext_fill_rect(0, 0, SCREEN_W, SCREEN_H, C_TRANS);
    g_draw_fb = 0;
    FW_OSD_FLUSH(0u, 0xFu);
}

#ifdef SHARE_END
#include "share_menu.inc"
#include "fx_sliders.inc"
#endif

static int begin_pb_draw(void) {
    AUTHOR_PB_OSD_PREP();
    FW_OSD_FLUSH(1u, 0xFu);
    FW_OSD_PLANE_SHOW(2u, 0u);
    FW_OSD_PLANE_SHOW(3u, 0u);
    FW_OSD_PLANE_SHOW(4u, 0u);
    FW_OSD_PLANE_SHOW(1u, 2u);
    g_draw_fb = pb_fb();
    if (g_draw_fb) return 1;
    FW_OSD_FLUSH(0u,0xFu);
    return 0;
}

static void draw_pb_chooser(void) {
    if (!begin_pb_draw()) return;
    ext_fill_rect(0, 0, SCREEN_W, 276, C_TRANS);
    ext_fill_rect(0, 276, SCREEN_W, SCREEN_H - 276, C_BG_RIGHT);
    ext_fill_rect(0, 276, SCREEN_W, 2, C_LINE);
    ext_draw_utf8(28, 294, "发送当前照片", k_ramp_white, 260);
    if (g_pb_photo_name[0])
        ext_draw_utf8(200, 294, g_pb_photo_name, k_ramp_amber, SCREEN_W - 24);

#ifdef SHARE_END
    share_button(20,350,190,90,"隔空投送",k_ramp_amber);
    share_button(222,350,188,90,"安卓互传",k_ramp_amber);
    share_button(422,350,132,90,"多选",k_ramp_amber);
    share_button(566,350,134,90,"取消",k_ramp_white);
#else
    ext_fill_rect(30, 350, 225, 90, C_HDR_BG);
    ext_draw_utf8(92, 382, "隔空投送", k_ramp_amber, 250);
    ext_fill_rect(275, 350, 225, 90, C_HDR_BG);
    ext_draw_utf8(337, 382, "安卓互传", k_ramp_amber, 495);
    ext_fill_rect(520, 350, 170, 90, C_HDR_BG);
    ext_draw_utf8(578, 382, "取消", k_ramp_white, 685);
#endif
    g_draw_fb = 0;
    FW_OSD_FLUSH(0u, 0xFu);
}

static u32 mta_pct(void) {
    u32 s = mta_st.sent_bytes, tot = mta_st.total_bytes;
    if (!tot || !s) return 0u;
    if (s >= tot) return 100u;
    if (tot > 0x01000000u) { s >>= 8; tot >>= 8; }
    u32 p = (s * 100u) / tot;
    return (p > 100u) ? 100u : p;
}

static void draw_pb_mta_picker(void) {
    if (!begin_pb_draw()) return;
    g_drawn_mta_st = mta_st.state;
    g_drawn_devs = mta_st.dev_count;
    u32 pct = mta_pct();
    g_drawn_pct = pct;
#ifdef SHARE_END
    g_drawn_requested = mta_requested();
#endif
    ext_fill_rect(0, 0, SCREEN_W, SCREEN_H, C_BG_RIGHT);
    ext_fill_rect(0, 0, SCREEN_W, 56, C_HDR_BG);
    ext_fill_rect(0, 56, SCREEN_W, 2, C_LINE);
    ext_draw_utf8(28, 16, "安卓互传", k_ramp_white, 200);
#ifdef SHARE_END
    if (PICK->count) share_count(200,16);
    else
#endif
    if (g_pb_photo_name[0])
        ext_draw_utf8(150, 16, g_pb_photo_name, k_ramp_amber, SCREEN_W - 24);

    const char *st_txt = "扫描设备 >";
    if (mta_st.state == 1u) st_txt = "扫描中 [停止]";
    else if (mta_st.state >= 2u && mta_st.state <= 3u) st_txt = "连接中 [停止]";
#ifdef SHARE_END
    else if (mta_st.state == 4u && !g_drawn_requested) st_txt = "连接中 [停止]";
#endif
    else if (mta_st.state == 4u) st_txt = "发送中 [停止]";
    else if (mta_st.state == 5u && mta_st.mta_count == 0u) st_txt = "未发现 [重扫]";
    ext_draw_utf8(28, 74, "选择手机", k_ramp_white, 260);
    ext_draw_utf8(450, 74, st_txt, k_ramp_amber, SCREEN_W - 24);
    ext_fill_rect(24, 114, SCREEN_W - 48, 2, C_DIV_SUB);

    for (int i = 0; i < 2; i++) {
        int ry = 124 + i * 70;
        char lbl[32];
        int ok = mta_get_dev_label((u32)i, lbl, (int)sizeof(lbl));
        if (ok) {
            ext_draw_utf8(28, ry + 18, lbl, k_ramp_white, SCREEN_W - 140);
            ext_draw_utf8(SCREEN_W - 120, ry + 18, "发送 >", k_ramp_amber, SCREEN_W - 24);
        } else {
            ext_draw_utf8(28, ry + 18, (i == 0) ? "附近手机 #1" : "附近手机 #2", k_ramp_white, 300);
            ext_draw_utf8(SCREEN_W - 80, ry + 18, "---", k_ramp_grey, SCREEN_W - 24);
        }
        ext_fill_rect(24, ry + 66, SCREEN_W - 48, 2, C_DIV_SUB);
    }

    ext_fill_rect(30, 290, 660, 78, C_HDR_BG);
    if ((mta_st.state == 4u || mta_st.state == 5u) && mta_st.sent_bytes > 0u) {
        u32 show_pct = (mta_st.state == 5u) ? 100u : pct;
        char buf[24];
        const char *pfx = (mta_st.state == 5u) ? "发送完成 " : "发送中 ";
        int p = 0;
        while (pfx[p]) { buf[p] = pfx[p]; p++; }
        if (show_pct >= 100u) {
            buf[p++] = '1'; buf[p++] = '0'; buf[p++] = '0';
        } else if (show_pct >= 10u) {
            buf[p++] = (char)('0' + (show_pct / 10u));
            buf[p++] = (char)('0' + (show_pct % 10u));
        } else {
            buf[p++] = (char)('0' + show_pct);
        }
        buf[p++] = '%';
        buf[p] = 0;
        int hw = ext_measure_utf8(buf);
        int hx = 30 + (660 - hw) / 2;
        ext_draw_utf8(hx, 308, buf, k_ramp_amber, 680);
        ext_fill_rect(50, 348, 620, 8, C_BG_RIGHT);
        int fw = (620 * (int)show_pct) / 100;
        if (fw > 0) ext_fill_rect(50, 348, fw, 8, k_ramp_amber[2]);
    } else {
        const char *hint = "安卓互传";
        if (mta_st.state == 1u) hint = "扫描中";
        else if (mta_st.state == 2u || mta_st.state == 3u) hint = "连接中";
#ifdef SHARE_END
        else if (mta_st.state == 4u && !g_drawn_requested) hint = "连接中";
#endif
        else if (mta_st.state == 4u) hint = "等待接收";
        else if (mta_st.state == 6u) {
#ifdef SHARE_END
            hint = mta_retry_target()<mta_st.dev_count ? "重试 >" : "重扫 >";
#else
            hint = "重试 >";
#endif
        }
        int hw = ext_measure_utf8(hint);
        int hx = 30 + (660 - hw) / 2;
        ext_draw_utf8(hx, 316, hint, k_ramp_amber, 680);
    }

#ifdef SHARE_END
    if (PICK->count) {
        share_button(24,400,214,62,"重扫",k_ramp_amber);
        share_button(252,400,214,62,"重选",k_ramp_white);
        share_button(480,400,214,62,"关闭",k_ramp_white);
    } else
#endif
    {
    ext_fill_rect(30, 400, 310, 62, C_HDR_BG);
    ext_draw_utf8(158, 419, "重扫", k_ramp_amber, 330);
    ext_fill_rect(380, 400, 310, 62, C_HDR_BG);
    ext_draw_utf8(508, 419, "关闭", k_ramp_white, 680);
    }
    g_draw_fb = 0;
    FW_OSD_FLUSH(0u, 0xFu);
}

static int pb_read_touch_xy(const u32 *msg, int *ox, int *oy) {
    /* Hardware touch track used by author's ADRP (0x055F93BC..0x055F93D8) */
    u32 cnt = MEM32(0xC142459Cu);
    if (cnt >= 1u && cnt <= 32u) {
        u32 pt = MEM32(0xC142459Cu + cnt * 16u + 0x78u);
        *ox = (int)(s16)(pt & 0xFFFFu);
        *oy = (int)((s32)pt >> 16);
        return 1;
    }
    return ext_read_touch_xy(msg, ox, oy);
}

/* Native 4-callback hooks for author's Page 0x4004 (AirDrop swipe-up entry) */
void ext_4004_enter(void) {
#ifdef SHARE_END
    PICK->count=0;
    PICK->epoch++;
#endif
    read_current_playback_photo();
    g_pb_mode = 1u;
    g_pb_mode_t0 = now_ms();
    g_pb_down = 0u;
    g_pb_airdrop_arg = 0xFu;
}

void ext_4004_draw(u32 arg) {
    pb_queued=0;
    if (g_pb_mode == 3u) {
        AUTHOR_4004_DRAW(arg);
        return;
    }
    g_pb_airdrop_arg = arg;
#ifdef SHARE_END
    if (g_pb_mode==4 && begin_pb_draw()) {
        share_draw();
        g_draw_fb=0;
        FW_OSD_FLUSH(0u,0xFu);
    }
#endif
    if (g_pb_mode == 1u) {
        draw_pb_chooser();
    } else if (g_pb_mode == 2u) {
        draw_pb_mta_picker();
    }
}

static void pb_send(u32 idx) {
#ifdef SHARE_END
    if (PICK->count) {
        mta_start_batch(idx,PICK->selected,PICK->count);
        return;
    }
#endif
    if (!g_pb_photo_name[0]) return;
    mta_set_target_file(g_pb_photo_path);
    mta_start_send_dev(0u,idx);
}

void ext_4004_msg(u32 ctx, const u32 *msg) {
    if (g_pb_mode == 3u) {
        AUTHOR_4004_MSG(ctx, msg);
        return;
    }
    if (!msg) return;
    u32 id = msg[2];
#ifdef SHARE_END
    if (g_pb_mode==4 && share_gesture(id,msg)) return;
#endif
    if (id == 0x10054u || id == 0x10055u) {
        if (g_pb_mode == 2u)
            mta_close_session();
        clear_pb_overlay();
        g_pb_mode = 0u;
        g_pb_down = 0u;
        AUTHOR_PAGE_SWITCH(0xC09BBF58u, 0x0A00u);
        return;
    }
    if (id == 0x400D0u) {
        int x = 0, y = 0;
        g_pb_down = 0;
        if (pb_read_touch_xy(msg, &x, &y)) {
            g_pb_down = 1u;
            g_pb_down_x = x;
            g_pb_down_y = y;
        }
        return;
    }
    if (id == 0x400D1u) {
        AUTHOR_TOUCH_UP_ACK();
#ifdef SHARE_END
        if (g_pb_down==2) { g_pb_down=0; return; }
#endif
        int x = 0, y = 0;
        if (!pb_read_touch_xy(msg, &x, &y) || (x == 0 && y == 0)) {
            if (g_pb_down) {
                x = g_pb_down_x;
                y = g_pb_down_y;
            }
        }
#ifdef SHARE_END
        if (g_pb_mode==4) {
            int tap=g_pb_down && (u32)(x-g_pb_down_x+32)<=64 && (u32)(y-g_pb_down_y+32)<=64;
            g_pb_down=0;
            if (tap) share_tap(g_pb_down_x,g_pb_down_y);
            return;
        }
#endif
        g_pb_down = 0u;
        if ((u32)(now_ms() - g_pb_mode_t0) < 250u) return;
        if (g_pb_mode == 1u && y >= 340 && y <= 460) {
#ifdef SHARE_END
            if (x>=416 && x<560) {
                g_pb_mode=4;
                g_pb_mode_t0=now_ms();
                share_open();
                request_pb_redraw();
                return;
            }
            if (x>=20 && x<216) {
#else
            if (x >= 20 && x <= 260) {
#endif
                dev_wifi_force_stop();
                clear_pb_overlay();
                g_pb_mode = 3u;
                g_pb_mode_t0 = now_ms();
                AUTHOR_4004_ENTER();
                u32 q[3];
                q[0] = 0x015F7875u;
                q[1] = g_pb_airdrop_arg;
                q[2] = 0u;
                osd_request(q);
            } else if (x >= 216 && x <= 505) {
#ifndef SHARE_END
                dev_wifi_force_stop();
#endif
                g_pb_mode = 2u;
                g_pb_mode_t0 = now_ms();
                mta_start_scan();
                request_pb_redraw();
            } else if (x >= 515 && x <= 700) {
                clear_pb_overlay();
                g_pb_mode = 0u;
                AUTHOR_PAGE_SWITCH(0xC09BBF58u, 0x0A00u);
            }
        } else if (g_pb_mode == 2u) {
            if (y >= 60 && y < 120) {
                if (mta_st.state >= 1u && mta_st.state <= 4u)
                    mta_stop();
                else
#ifdef SHARE_END
                    mta_scan_full();
#else
                    mta_start_scan();
#endif
                request_pb_redraw();
            } else if (y >= 124 && y < 264) {
                u32 idx = (u32)((y - 124) / 70);
                char tmp[8];
                if (mta_st.state < 1u || mta_st.state > 4u) {
                    if (mta_get_dev_label(idx, tmp, (int)sizeof(tmp))) {
#ifndef SHARE_END
                        g_pb_last_dev = idx;
#endif
                        pb_send(idx);
                        request_pb_redraw();
                    }
                }
            } else if (y >= 290 && y < 370) {
                if (mta_st.state == 6u) {
#ifdef SHARE_END
                    u32 target=mta_retry_target();
                    if (target<mta_st.dev_count) pb_send(target);
                    else mta_scan_full();
#else
                    pb_send(g_pb_last_dev);
#endif
                    request_pb_redraw();
                }
            } else if (y >= 400 && y <= 470) {
#ifdef SHARE_END
                if (PICK->count && x>=244 && x<474) {
                    mta_close_session();
                    g_pb_mode=4;
                    share_page(0);
                    request_pb_redraw();
                } else
#endif
                if (x < 360) {
                    if (mta_st.state >= 1u && mta_st.state <= 4u)
                        mta_stop();
#ifdef SHARE_END
                    mta_scan_full();
#else
                    dev_wifi_force_stop();
                    mta_start_scan();
#endif
                    request_pb_redraw();
                } else {
                    mta_close_session();
                    clear_pb_overlay();
                    g_pb_mode = 0u;
                    AUTHOR_PAGE_SWITCH(0xC09BBF58u, 0x0A00u);
                }
            }
        }
        return;
    }
}

void ext_4004_exit(void) {
#ifdef SHARE_END
    PICK->epoch++;
    PICK->count=0;
#endif
    pb_queued=0;
    if (g_pb_mode == 3u) {
        AUTHOR_4004_EXIT();
    } else {
        mta_close_session();
        clear_pb_overlay();
    }
    g_pb_mode = 0u;
    g_pb_down = 0u;
}

static u32 ext_global_msg(u32 ctx, const u32 *msg) {
    if (msg) {
        u32 id = msg[2];
#ifdef LUT_PAGE
        extern volatile u32 trace_input[4],trace_count;
        if(id-0x10000u<0x20000u || id-0x400d0u<=11u) trace_input[trace_count++&3]=id;
#if LUT_TNCS == 59
        if(PAGE_NOW==ALBUM_PAGE && id-0x400d0u<12)album_touch(id);
        if(fx_drag.word && !FX_SHEET)fx_drag.word=0;
        if (assist_on && id-0x10030u<4u) assist_key(id-0x10030u);
#endif
        if (PAGE_NOW==PHOTO_PAGE) {
            extern void dev_shutter_event(void);
            if (id==0x10032u || id==0x10033u) dev_shutter_event();
            int x=-1,y=-1;
            if (id-0x400D0u<=1u || (hud_down && (id==0x400D3 || id-0x400D6u<4u)))
                ext_read_touch_xy(msg,&x,&y);
            if (lut_input(msg,x,y)) goto handled;
        }
#endif
        /* Playback single view: the author's ADRP readiness gate can reject
         * the swipe-up entry, leaving the share chooser unreachable.  The
         * chooser itself is already provided by our 0x4004 callbacks, so
         * open it directly while the finger is still in the single view. */
        if (id == 0x400D6u && PAGE_NOW && MEM32(PAGE_NOW) == 0x0A00u &&
#if LUT_TNCS == 59
            !album_pinch &&
#endif
            !MEM32(0xc144b82cu) && !MEM32(0xc144b948u) && MEM16(0xc144b78cu)<=100 &&
            MEM32(0xC144B784u + 0x1C8u) == 0u && !g_pb_mode) {
            g_pb_mode_t0 = now_ms();
            g_pb_down = 0u;
            AUTHOR_PAGE_SWITCH(0xC09BBF58u, PAGE_PLAYBACK);
            goto handled;
        }
        if (id == 0x4Au) {
            return 0u;
        }
        {
            u32 paddr = PAGE_NOW;
            if (paddr && MEM32(paddr) == 0x1D00u) {
                if (id == 0x10054u || id == 0x400D1u) {
                    dev_log_line("USB_NB", "1D00_EXIT -> 0B00", 1);
                    if (m1_wifi_state() > 0) dev_keep_wifi = 1u;
                    AUTHOR_PAGE_SWITCH(0xC09BBF58u, PAGE_SETTINGS);
                    MEM32(0xC14E1250u) = 0u;
                    goto handled;
                }
                if (id == 0x10055u || id == 0x20077u || id == 0x400D0u)
                    goto handled;
            }
        }
    }
    if (msg && in_0b00_new_ui()) {
        u32 id = msg[2];
        u32 sub = AUTHOR_MENU_SUB;
#if LUT_TNCS == 59
        if(ratio_page() && ratio_touch(msg))goto handled;
        if (g_panel_open || settings_list(AUTHOR_MENU_TAB,sub)) {
            if(!g_panel_open && MENU_MOVING && id-0x400d0u<12u) {
                g_down_x=g_down_in_ext=0;
                goto pass;
            }
#else
        if (g_panel_open || sub == SUB_BASIC_SETTINGS) {
#endif
            if (g_panel_open && (id == 0x10054u || id == 0x10055u)) {
                close_pane_and_restore();
                goto handled;
            }
            if (id == 0x400D0u) {
                int x = 0, y = 0;
                g_down_in_ext = 0;
                g_down_x = 0;
                if (ext_read_touch_xy(msg, &x, &y)) {
                    g_down_x = x;
                    g_down_y = y;
                    if (g_panel_open ? x >= PANE_X : in_btn(x, y)) {
                        g_down_in_ext = 1u;
#if LUT_TNCS == 59
                        if(!g_panel_open)goto pass; /* allow the native drag recognizer */
#endif
                        goto handled;
                    }
                    /* Tapping left sidebar switches category tab immediately */
                    g_panel_open = 0u;
                }
            } else if (id == 0x400D1u) {
                int x = g_down_x, y = g_down_y;
                g_down_x = 0;
#if LUT_TNCS == 59
                if (x>=PANE_X && g_down_in_ext!=2 && !g_panel_open) {
                    int rx,ry;
                    if(ext_read_touch_xy(msg,&rx,&ry) && rx>=PANE_X && (u32)ry<SCREEN_H &&
                       (ry-y>=80 || y-ry>=60) && (u32)(rx-x+120)<=240) {
                        g_down_in_ext=0;
                        settings_step(ry<y);goto handled;
                    }
                }
#endif
                if (g_down_in_ext) {
                    int rx = 0, ry = 0;
                    u32 down = g_down_in_ext;
                    g_down_in_ext = 0u;
                    if (down == 2) goto handled; /* swipe already changed pages */
                    if (ext_read_touch_xy(msg, &rx, &ry) && (rx != 0 || ry != 0)) {
#if LUT_TNCS == 59
                        if(!g_panel_open && (!in_btn(rx,ry) || (sub && settings_row(y)!=settings_row(ry))))goto handled;
#endif
#if defined(LUT_PAGE) && LUT_TNCS != 59
                        if (!g_panel_open && y-ry >= 60) { open_settings_pane(3); goto handled; }
                        if (g_panel_open == 3 && ry-y >= 60) { close_pane_and_restore(); goto handled; }
#endif
                        if (ry-y > 35 || y-ry > 35 || rx-x > 55 || x-rx > 55) goto handled;
                    }
                    handle_settings_click(x, y);
                    goto handled;
                }
                g_set_draw_countdown = 3u;
            } else if (id >= 0x400D2u && id <= 0x400DBu) {
                int x = 0, y = 0;
#if LUT_TNCS == 59
                if(!g_panel_open && g_down_x>=PANE_X && id-0x400D6u<2u) {
                    if(g_down_in_ext!=2) {
                        g_down_in_ext=2;
                        settings_step(id==0x400D6u);
                    }
                    goto handled;
                }
                if(!g_panel_open)goto pass;
#elif defined(LUT_PAGE)
                if (g_down_x >= PANE_X && g_down_in_ext != 2 &&
                    ((!g_panel_open && id == 0x400D6u) || (g_panel_open == 3 && id-0x400D6u<4u))) {
                    g_down_in_ext = 2;
                    if (!g_panel_open) open_settings_pane(3);
                    else if (id == 0x400D7u) close_pane_and_restore();
                    goto handled;
                }
#endif
                if (g_down_in_ext || (ext_read_touch_xy(msg, &x, &y) && (g_panel_open ? x >= PANE_X : in_btn(x, y))))
                    goto handled;
            }
        } else if (sub == SUB_CONN_SETTINGS) {
            if (id == 0x400D0u) {
                int x = 0, y = 0;
                if (ext_read_touch_xy(msg, &x, &y) && x >= PANE_X && x < ENTRY_RIGHT && y >= 410 && y < 480) {
                    g_down_in_ext = 1u;
                    goto handled;
                }
            } else if (id == 0x400D1u && g_down_in_ext) {
                g_down_in_ext = 0u;
                if (m1_wifi_state() > 0) {
                    dev_wifi_force_stop();
                    request_redraw();
                }
                goto handled;
            }
        } else if (id == 0x400D1u || id == 0x400D6u) {
            g_set_draw_countdown = 2u;
        }
    }
#if LUT_TNCS == 59
pass:
#endif
    if (g_orig_global_msg)
        return ((fn_global_msg_t)g_orig_global_msg)(ctx, msg);
    return 1u;
handled:
#ifdef LUT_PAGE
    /* Mirror v149 015FFBBE..015FFBCE only for input consumed here. */
    if ((msg[2]-0x400d0u<12 || msg[2]-0x10000u<0x20000u) &&
        !((u32 (*)(u32))0x015fff35u)(msg[2])) MEM32(0x416d6cd4u)++;
#endif
    return 0u;
}

/* ----------------------------------------------------------- Dynamic hooks & tick */
static void ensure_dynamic_hooks(void) {
    u32 web_target = (u32)ext_web_v;
    u32 want_web = encode_branch(B_OP, 0x14F5B0u, web_target);
    u32 cur_web = MEM32(VIEW + 0x14F5B0u);

    u32 cur_gmsg = MEM32(GLOBAL_MSG_PTR);
    int gmsg_diff = (cur_gmsg && cur_gmsg != (u32)ext_global_msg);

    if (!gmsg_diff && cur_web == want_web)
        return;

    dis_dsp();
    if (gmsg_diff) {
        g_orig_global_msg = cur_gmsg;
        MEM32(GLOBAL_MSG_PTR) = (u32)ext_global_msg;
        dcache_drop(GLOBAL_MSG_PTR & 0x0FFFFFFFu, (GLOBAL_MSG_PTR & 0x0FFFFFFFu) + 3u);
    }
    if (cur_web != want_web) {
        u32 t = decode_branch_target(0x14F5B0u, cur_web);
        if (t && t != web_target) g_orig_web = t;
        else if (cur_web == OLD_WEB) g_orig_web = 0u;
        MEM32(VIEW + 0x14F5B0u) = want_web;
        dcache_drop(0x14F5B0u, 0x14F5B3u);
    }
    icache_flush();
    ena_dsp();
}

void ext_tick(void) {
#ifdef LUT_PAGE
    lut_tick();
#endif
    if (g_pb_mode == 3u) return;
    if (!g_logged_tick) {
        g_logged_tick = 1u;
        blog_str("[5] EXT_TICK page="); blog_hex(PAGE_NOW); blog_nl();
        dev_log_begin("BOOT");
        dev_log_str("[5] EXT_TICK page="); dev_log_hex(PAGE_NOW);
        dev_log_str(" gmsg="); dev_log_hex(g_orig_global_msg);
        dev_log_end(1);
    }
    u32 t = now_ms();
    /* A normal 32-bit millisecond rollover must not discard a live worker. */
    u32 restarted = t < g_last_ms && g_last_ms-t < 0x80000000u;
#if LUT_TNCS == 59
    album_tick(t);
    hdmi_tick(t);
    backup_tick(t);
#endif
    g_last_ms = t;

    ensure_dynamic_hooks();
    if (MEM32(0xC14E1250u) == 0xFFFFFFFFu) MEM32(0xC14E1250u) = 0u;
    mta_tick(restarted);
#ifdef SHARE_END
    fx_tick(t);
    if (g_pb_mode==4) {
        share_tick();
        if (PICK->published==PICK->epoch && PICK->ready!=PICK->drawn) request_pb_redraw();
    }
#endif

    if (g_pb_mode == 2u) {
        u32 paddr = PAGE_NOW;
        u32 pid = paddr ? MEM32(paddr) : 0u;
        if (pid != g_pb_last_pid ||
            mta_st.state != g_drawn_mta_st ||
            mta_st.dev_count != g_drawn_devs ||
#ifdef SHARE_END
            (mta_st.state == 4u && mta_requested() != g_drawn_requested) ||
#endif
            (mta_st.state == 4u && mta_pct() != g_drawn_pct)) {
            g_pb_last_pid = pid;
            request_pb_redraw();
        }
    }

    if (in_0b00_new_ui()) {
        if (MEM32(0xC14E1250u) != 0u) MEM32(0xC14E1250u) = 0u;
        u32 tab = AUTHOR_MENU_TAB;
        u32 sub = AUTHOR_MENU_SUB;
        if (!g_in_settings || tab != g_last_tab || sub != g_last_sub) {
            if (g_in_settings && (sub != g_last_sub || tab != g_last_tab) && g_panel_open) {
                g_panel_open = 0u;
                g_down_x = g_down_in_ext = 0;
            }
            g_in_settings = 1u;
            g_last_tab = tab;
            g_last_sub = sub;
            if(g_panel_open==2) request_redraw();
            if (sub == SUB_BASIC_SETTINGS || sub == SUB_CONN_SETTINGS)
                g_set_draw_countdown = 3u;
        }

        volatile u8 *fb = menu_fb();
        u32 since = t - g_last_redraw_ms;
#if LUT_TNCS == 59
        if(ratio_page()) {
            if(fb && fb[64*720+180]!=0x97 && since>=120) request_redraw();
            return;
        }
        ratio_reset();
        if (!g_panel_open && settings_list(tab,sub)) {
            if(fb && !MENU_MOVING && since>=120 &&
               (fb[track_y(sub)*720+705]!=MENU_MARK ||
                (sub==SUB_BACKUP && (backup_drawn!=backup_state || fb[settings_y(2)*720+(movie_unlocked?677:635)]!=0xdb ||
                                    fb[settings_y(4)*720+(portrait_on?677:635)]!=0xdb ||
                                    fb[settings_y(5)*720+(electronic_shutter()?677:635)]!=0xdb ||
                                    fb[settings_y(6)*720+(external_video()?677:635)]!=0xdb)) ||
                (sub==SUB_BASIC_SETTINGS && ((preview_ready && fb[settings_y(5)*720+(preview_on?677:635)]!=0xdb) ||
                         fb[settings_y(6)*720+(assist_on?677:635)]!=0xdb))))request_redraw();
            return;
        }
#endif
        if (g_panel_open) {
            int wiped = (fb && fb[30 * SCREEN_W + PANE_X + 4] != C_HDR_BG);
#if LUT_TNCS == 59
            if(g_panel_open==4 && options_drawn!=options_error)wiped=1;
#endif
#if defined(LUT_PAGE) && LUT_TNCS != 59
            /* The native first page uses the same header colour. */
            if (g_panel_open == 3 && fb && preview_ready)
                wiped |= fb[94 * SCREEN_W + (preview_on ? 677 : 635)] != 0xdb;
#endif
            if ((wiped && since >= 200u) || m1_wifi_state() != g_drawn_wst) {
                request_redraw();
            }
#if LUT_TNCS != 59
        } else if (sub == SUB_BASIC_SETTINGS) {
            int wiped = (fb && (fb[(BTN_Y + BTN_H - 2) * SCREEN_W + TEXT_X + 10] != C_DIV_SUB ||
                                fb[(SCREEN_H - 2) * SCREEN_W + TEXT_X + 10] != C_DIV_SUB));
            if (g_set_draw_countdown > 0u) {
                g_set_draw_countdown--;
                request_redraw();
            } else if (wiped && since >= 200u) {
                request_redraw();
            }
#endif
        } else if (sub == SUB_CONN_SETTINGS) {
            int wiped = (fb && fb[410 * SCREEN_W + TEXT_X + 10] != C_DIV_SUB);
            if (g_set_draw_countdown > 0u) {
                g_set_draw_countdown--;
                request_redraw();
            } else if ((wiped && since >= 200u) || m1_wifi_state() != g_drawn_wst) {
                request_redraw();
            }
        }
    } else {
        menu_queued=0;
#if LUT_TNCS == 59
        ratio_reset();
#endif
        g_in_settings = 0u;
        g_last_tab = ~0u;
        g_last_sub = ~0u;
        g_set_draw_countdown = 0u;
        g_need_full_restore = 0u;
        g_panel_open = 0u;
        g_down_x = 0;
        g_down_in_ext = 0u;
    }
}

int ext_http_filter(const u32 *m) {
    if (!m) return 0;
    return dev_http_request(m[1], (const char *)m[2]);
}

/* Veneers chaining cleanly to author's 3.2+ handlers without clobbering any register */
__asm__(
    ".text\n"
    ".global ext_tick_v\n"
    "ext_tick_v:\n"
    "  push {r0-r3, r12, lr}\n"
    "  bl ext_tick\n"
    "  pop {r0-r3, r12, lr}\n"
    "  b author_tick_v\n"

    ".global ext_web_v\n"
    "ext_web_v:\n"
    "  mov r0, r4\n"
    "  bl ext_http_filter\n"
    "  cmp r0, #0\n"
    "  popne {r0, r4, r5, r6, pc}\n"
    "  ldr r12, =g_orig_web\n"
    "  ldr r12, [r12]\n"
    "  cmp r12, #0\n"
    "  bxne r12\n"
    "  ldr r0, [r4, #8]\n"
    "  ldr pc, =0x0014F5B4\n"

    /* Successful link only. Release the mode lock taken by 150BF4; the
     * unplug handler's full settings reset would tear down the new link.
     * Both callbacks share the same frame and r5=GUI at the dial dispatch. */
    ".global hdmi_route_v\n"
    "hdmi_route_v:\n"
    "  ldr r2, =hdmi_live_session\n"
    "  mov r1, #0\n"
    "  str r1, [r2]\n"
    "  ldr r1, =dev_hdmi_live\n"
    "  ldr r1, [r1]\n"
    "  cmp r1, #1\n"
    "  bne 1f\n"
    "  ldr r1, [r5, #0x184]\n"
    "  ldr r1, [r1]\n"
    "  cmp r1, #0\n"
    "  cmpne r1, #0x2100\n"
    "  cmpne r1, #0xB00\n"
    "  bne 1f\n"
#if LUT_TNCS == 59
    "  mov r0, #1\n"
    "  bl hdmi_start\n"
#else
    "  mov r1, #1\n"
    "  str r1, [r2]\n"
#endif
    "2:ldr r1, =0xC09C3054\n"
    "  mov r0, #0\n"
    "  strb r0, [r1]\n"
    "  ldr pc, =0x00150D40\n"
    "1:mov r1, #0xA00\n"
    "  ldr pc, =0x00150CEC\n"
    ".global hdmi_remove_v\n"
    "hdmi_remove_v:\n"
    "  mov r0, #0\n"
    "  ldr r2, =hdmi_live_session\n"
    "  ldr r1, [r2]\n"
    "  str r0, [r2]\n"
    "  cmp r1, #1\n"
    "  bne 3f\n"
#if LUT_TNCS == 59
    /* After a real disconnect, keep the stock mode reapply at 150D34.
     * Resetting just the LCD leaves the ISP on its HDMI stride. */
    "  ldr r1, =0xC150B2BC\n"
    "  ldrb r1, [r1]\n"
    "  cmp r1, #0\n"
    "  bne 4f\n"
    "  bl hdmi_start\n"
    "  mov r0, #0\n"
    "  b 3f\n"
    "4:\n"
#endif
    "  ldr r1, [r5, #0x184]\n"
    "  cmp r1, #0\n"
    "  beq 3f\n"
    "  ldr r1, [r1]\n"
    "  cmp r1, #0\n"
    "  cmpne r1, #0x2100\n"
    "  beq 2b\n"
    "3:ldr pc, =0x00150D34\n"
    ".ltorg\n"
);

static void patch_br(u32 addr,u32 old_w,u32 op,u32 dst);
#if LUT_TNCS == 59
#include "play_video.inc"
#include "shutdown.inc"
#endif
static void ext_wait_worker(u32 *arg) {
    (void)arg;
    u32 want_tick = encode_branch(BL_OP, 0x0262F8u, (u32)author_tick_v);
    u32 cur = 0u;
    int ready = 0;

    for (int i = 0; i < 50; i++) {
        cur = MEM32(VIEW + 0x0262F8u);
        if (cur == want_tick) {
            ready = 1;
            break;
        }
        if (i == 0 || i == 5 || i == 15 || i == 49) {
            blog_str("[2] WAIT i="); blog_hex((u32)i);
            blog_str(" tick="); blog_hex(cur);
            blog_nl();
        }
        dly_tsk(200);
    }

    if (!ready) {
        dev_log_line("BOOT", "AUTHOR_TIMEOUT", 1);
        blog_str("[3] TIMEOUT tick="); blog_hex(cur); blog_nl();
        blog_flush();
        return;
    }

    dly_tsk(300);
#ifdef LUT_PAGE
    lut_load_bank();  /* File worker only, before input dispatch is extended. */
#if LUT_TNCS == 59
    ratio_load();
    fx_load();
    sound_load();
    shutdown_load();
#endif
#endif

    blog_str("[3] AUTHOR_READY tick="); blog_hex(MEM32(VIEW + 0x0262F8u));
    blog_str(" web="); blog_hex(MEM32(VIEW + 0x14F5B0u));
    blog_str(" hdmi="); blog_hex(MEM32(VIEW + 0x150CA4u));
    blog_str(" gmsg="); blog_hex(MEM32(GLOBAL_MSG_PTR));
    blog_nl();
    dev_log_begin("BOOT");
    dev_log_str("[3] AUTHOR_READY web="); dev_log_hex(MEM32(VIEW + 0x14F5B0u));
    dev_log_str(" hdmi="); dev_log_hex(MEM32(VIEW + 0x150CA4u));
    dev_log_str(" gmsg="); dev_log_hex(MEM32(GLOBAL_MSG_PTR));
    dev_log_end(1);

    dis_dsp();
#if LUT_TNCS == 59
    patch_br(0x18224u,encode_branch(BL_OP,0x18224u,0x1000acu),BL_OP,(u32)sound_dispatch);
    video_install();
    shutdown_install();
#endif
    /* Chain after the author's screen callback, not over either veneer. */
    if (MEM32(VIEW + 0x5A4B8u) == 0xEB560295u &&
        MEM32(VIEW + 0x5A4C0u) == 0xEB56035Bu &&
        MEM32(VIEW + 0x5A4BCu) == 0xE5960000u) {
        MEM32(VIEW + 0x5A4BCu) = encode_branch(BL_OP, 0x5A4BCu, (u32)sp_post_v);
        dcache_drop(0x5A4BCu, 0x5A4BFu);
        sp_ready = 1u;
    }
    MEM32(VIEW + 0x0262F8u) = encode_branch(BL_OP, 0x0262F8u, (u32)ext_tick_v);
    dcache_drop(0x0262F8u, 0x0262FBu);
    icache_flush();
    ena_dsp();

    ensure_dynamic_hooks();

    blog_str("[4] HOOKS_INSTALLED OK cpu2="); blog_hex(g_cpu2_rc);
    blog_str(" usb="); blog_hex(MEM32(VIEW + 0x0B4D14u));
    blog_nl();
    blog_flush();
    dev_log_begin("BOOT");
    dev_log_str("[4] HOOKS_INSTALLED cpu2="); dev_log_hex(g_cpu2_rc);
    dev_log_str(" SP="); dev_log_u32(sp_ready);
    dev_log_str(" usb="); dev_log_hex(MEM32(VIEW + 0x0B4D14u));
    dev_log_str(" orig_gmsg="); dev_log_hex(g_orig_global_msg);
    dev_log_end(1);
}

static void patch_word(u32 addr, u32 old_w, u32 new_w) {
    if (MEM32(VIEW + addr) == old_w) {
        MEM32(VIEW + addr) = new_w;
        dcache_drop(addr, addr + 3u);
    }
}

static void patch_br(u32 addr, u32 old_w, u32 op, u32 dst) {
    patch_word(addr, old_w, encode_branch(op, addr, dst));
}

#if LUT_TNCS == 59
#include "play_orientation.inc"
static void movie_install(void) {
    /* V61 CAnyLens 4K100: both profile blocks and all four callers must match. */
    if(MEM32(VIEW+0x11b1c4u)!=0xeb2031f9u || MEM32(VIEW+0x7fbbcu)!=0xeb229f82u ||
       MEM32(VIEW+0x86150u)!=0xeb228621u || MEM32(VIEW+0x8753cu)!=0xeb228126u)return;
    u32 crc=mta_crc32_update(~0u,(const u8 *)(VIEW+0x927954u),292);
    if(mta_crc32_final(mta_crc32_update(crc,(const u8 *)(VIEW+0x927df8u),28))!=0xbd302b9fu)return;
    patch_br(0x927954u,0xe59fc100u,B_OP,(u32)movie_gate);
    movie_available=MOVIE_LOW;
}
#endif

#ifdef LUT_PAGE
#ifdef LUT_STOCK_RESTORE
volatile u32 stock_state;
#endif
__attribute__((used,noinline)) void lut_bss_begin(u32 admission) {
#ifdef LUT_GRADE
    /* The adapter lives outside EXT_BSS, directly before ADRP. */
    for (volatile u32 *p = (volatile u32 *)0x4164f800u; p < (volatile u32 *)0x4164ff00u; p++)
        *p = 0u;
#endif
    for (volatile u32 *p = (volatile u32 *)EXT_BSS; p < (volatile u32 *)(EXT_BSS + EXT_BSS_SIZE); p++)
        *p = 0u;
#ifdef LUT_STOCK_RESTORE
    /* ext_entry passes the admission result in r0, before v149 resolves a look. */
    stock_state=admission==2 ? STOCK_WAIT : STOCK_READY;
#else
    (void)admission;
#endif
}
#endif
void ext_begin(void) {
#ifdef SHARE_END
    /* v149's initial upper copy is now complete. */
    PICK->busy=PICK->epoch=PICK->published=PICK->count=0;
#endif
#ifndef LUT_PAGE
    for (volatile u32 *p = (volatile u32 *)EXT_BSS; p < (volatile u32 *)(EXT_BSS + EXT_BSS_SIZE); p++)
        *p = 0u;
#endif
    sp_level = 2u;

    blog_str("[1] EXT_BEGIN tick="); blog_hex(MEM32(VIEW + 0x0262F8u));
    blog_str(" bar="); blog_hex(MEM32(VIEW + 0x12A324u));
    blog_str(" tap="); blog_hex(MEM32(VIEW + 0x1320C0u));
    blog_nl();
    /* Only the file worker writes EXTBOOT.LOG, on success or timeout. */

    g_cpu2_rc = 0u; /* Leave CPU2 100% stock at boot for AirDrop compatibility */
    /* Hook native USB mode selector byte read at 0x000B1958 (ldrb r0, [r3, #0xc]) */
    static const u32 k_wp[][3] = {
        {0x2ED74Cu, OLD_EP0_OUT_ACK,    ARM_NOP},
        {0x2ED2C0u, OLD_EP_WAIT_MSK,    NEW_EP_WAIT_MSK},
        {0x0B4DB0u, OLD_UVC_PID,        NEW_UVC_PID},
        {0x0AAEF8u, OLD_WIFI_USB_CMP,   NEW_WIFI_USB_CMP},
        {0x02AD98u, OLD_VBUS_REBOOT,    NEW_VBUS_REBOOT},
        {0x0B4C00u, OLD_USBTASK_REBOOT, NEW_USBTASK_REBOOT},
        {0x0267B0u, OLD_TOUCH_USB,      NEW_TOUCH_USB},
        {0x0267DCu, OLD_TOUCH_USB,      NEW_TOUCH_USB},
        {0x129138u, OLD_LV_1D02_A,      NEW_LV_1D02_A},
        {0x128E38u, OLD_LV_1D02_B,      NEW_LV_1D02_B},
        {0x150988u, 0xE92D4030u,        0xE12FFF1Eu},
        {0x12A3F8u, 0x0AFFFF5Au,        0xEAFFFF5Au},
        {0x12AAC8u, 0x0A000001u,        0xEA000001u},
        {0x025C40u, 0xEB01F11Fu,        ARM_NOP},
        {0x025C44u, 0xEB020E1Fu,        ARM_NOP},
        {0x14E198u, 0xE3A00000u,        0xEA000085u},
    };
    dis_dsp();
#if LUT_TNCS == 59
    play_install();
    movie_install();
    patch_br(0x3757a4u,0xeaf69611u,B_OP,(u32)assist_gate);
    if(MEM32(VIEW+0x13e3a8u)==0xe59f0150u && MEM32(VIEW+0x13e3acu)==0xe1540000u)
        patch_br(0x13e3b0u,0x2bffff6eu,0x2b000000u,(u32)movie_limit);
#endif
    shutter_install();
    u32 meter_ready = meter_fast_install();
    u32 es_ready = es_refresh_install();
#ifdef LUT_ISP_V1
    if(isp1_bound()) {
#ifdef LUT_ISP_SYNC
        isp_sync_install();
#endif
#ifndef LUT_ISP_MAIN
        /* Legacy v1 only. Leave the v1.3 NR call intact at every gain. */
        patch_br(0x3d6cbcu,0x1b1534dcu,0x1b000000u,(u32)isp1_live_nr);
#endif
        preview_install();
    }
#elif defined(LUT_PAGE)
    preview_install();
#endif
    patch_br(0x0B1958u, OLD_USB_SEL,     BL_OP,   (u32)usb_sel_v);
    patch_br(0x0B1C40u, OLD_USB_PLUG,    B_OP,    (u32)usb_plug_v);
    patch_br(0x0B1CC8u, OLD_USB_UNPLUG,  B_OP,    (u32)usb_unplug_v);
    patch_br(0x150AACu, OLD_USB_UI,      B_OP,    (u32)usb_ui_v);
    patch_br(0x1862D4u, OLD_1D00_OPEN,   B_OP,    (u32)usb_1d00_v);
    patch_br(0x14930Cu, OLD_PGSW,        B_OP,    (u32)usb_pgsw_v);
    if (MEM32(VIEW+0x150CA0u)==0xEB000071u && MEM32(VIEW+0x150CA8u)==0x0A00000Fu &&
        MEM32(VIEW+0x15DDD8u)==0xE5C1001Cu && MEM32(VIEW+0x150D40u)==0xEB00261Cu &&
        MEM32(VIEW+0x150CF0u)==0xEBFFE185u && MEM32(VIEW+0x150D30u)==0xE3A00000u &&
        MEM32(VIEW+0x150CA4u)==0x03A01C0Au) {
        patch_br(0x150D30u,0xE3A00000u,B_OP,(u32)hdmi_remove_v);
        patch_br(0x150CA4u,0x03A01C0Au,0x0A000000u,(u32)hdmi_route_v);
        patch_br(0x344D8u,0xEBFFFFADu,BL_OP,(u32)hdmi_choose);
    }
    patch_br(0x1639ECu, OLD_WIFI_STOP,   B_OP,    (u32)wifi_stop_v);
    patch_br(0x185F00u, OLD_1D00_WSESS,  BL_OP,   (u32)dev_wifi_sess_guard);
    patch_br(0x30B958u, OLD_UVC_EP0_GET, BL_OP,   (u32)dev_uvc_ep0_hook);
    patch_br(0x30B988u, OLD_UVC_EP0_SET, BL_OP,   (u32)dev_uvc_ep0_hook);
    patch_br(0x2EC26Cu, OLD_USB_SETUP,   BL_OP,   (u32)dev_usb_setup_hook);
    patch_br(0x015DD4u, OLD_UVC_TX,      BL_OP,   (u32)dev_uvc_tx_hook);
    patch_br(0x2FEEA8u, OLD_UVC_CFG_BL,  BL_OP,   (u32)dev_uvc_cfgdesc_hook);
    for (u32 i = 0u; i < (sizeof(k_wp) / sizeof(k_wp[0])); i++)
        patch_word(k_wp[i][0], k_wp[i][1], k_wp[i][2]);
    if (MEM32(VIEW + 0x85D94Cu) == OLD_UVC_FRM_W) {
        MEM32(VIEW + 0x85D94Cu) = 0xD0050000u; /* wWidth=1280 (0x0500), wHeight_lo=0xD0 */
        MEM32(VIEW + 0x85D950u) = 0xC2000002u; /* wHeight_hi=0x02 (720), dwMinBitRate=0x01C20000 */
        MEM32(VIEW + 0x85D954u) = 0x84000001u; /* dwMaxBitRate=0x03840000 */
        MEM32(VIEW + 0x85D958u) = 0x01FC0003u; /* dwMaxVideoFrameBufferSize=0x0001FC00 */
        dcache_drop(0x85D94Cu, 0x85D95Bu);
    }
    if (MEM32(VIEW + 0x54B188u) == OLD_UVC_TBL0) {
        MEM32(VIEW + 0x54B188u) = 0x00020002u; /* numFormats=2, numFrames=2 */
        MEM32(VIEW + 0x54B18Cu) = 0x02800500u; /* w1=1280, w2=640 */
        MEM32(VIEW + 0x54B194u) = 0x02D00000u; /* h1=720 */
        MEM32(VIEW + 0x54B198u) = 0x007801E0u; /* h2=480 */
        MEM32(VIEW + 0x54B1A0u) = 0x01680000u; /* maxBR1 = 96KB*8*30 */
        MEM32(VIEW + 0x54B1A4u) = 0x00BB8000u; /* maxBR2 = 50KB*8*30 */
        MEM32(VIEW + 0x54B1B4u) = 0x00BB8000u; /* minBR1 = 50KB*8*30 */
        MEM32(VIEW + 0x54B1B8u) = 0x005DC000u; /* minBR2 = 25KB*8*30 */
        MEM32(VIEW + 0x54B1C8u) = 0x00018000u; /* maxFS1 = 96 KB */
        MEM32(VIEW + 0x54B1CCu) = 0x0000C800u; /* maxFS2 = 50 KB */
        MEM32(VIEW + 0x54B1DCu) = 0x0000C800u; /* minFS1 = 50 KB */
        MEM32(VIEW + 0x54B1E0u) = 0x00006400u; /* minFS2 = 25 KB */
        dcache_drop(0x54B188u, 0x54B1E3u);
    }
    icache_flush();
    ena_dsp();

    dev_log_begin("BOOT");
    dev_log_str("[1] EXT_BEGIN cpu2_rc="); dev_log_hex(g_cpu2_rc);
    dev_log_str(" P_AE2="); dev_log_u32(meter_ready);
    dev_log_str(" ES33="); dev_log_u32(es_ready);
    dev_log_end(1);

    u32 a = 0;
    file_job(ext_wait_worker, &a, 4);
}
#ifdef LUT_PAGE
#pragma clang attribute pop
#endif
