/* M1 3.2+ v149. Page 4003, paged LUTs. V56 uses compact pointer-free
 * A profiles on TNCS for both the baked-in M9 and the optional SD bank. */
#include "../module/mod.h"
#include "mta_dev.h"
#include "soft_peak.h"
#include "lut_profile.h"
#if LUT_TNCS == 59
#include "ratio.h"
#include "lut_builtin.h"
extern volatile u32 assist_on;
extern void assist_toggle(void);
#endif
#pragma clang attribute push(__attribute__((noinline)), apply_to=function)

#define PRIMARY 0x0164D1B0u
#define NATIVE_REC 0x0160C3B4u
#define BANK    (MTA_RAM+0xc00u)
#define GAMMA   0x0164DF00u
#define MARK    MEM32(0xC1411088u)
#define PANEL   0x4003u
#define FRAME   MEM32(0x416D6AD0u)
#define PRESS   MEM32(0x416D6B74u)
#define CACHE   MEM32(0x416D5BB8u)
#define POST    ((void (*)(u32,u32))0x015E09BDu)
#define ROLL    ((u32 (*)(void))0x015E6A75u)
#define DIAL    ((u32 (*)(void))0x0015A5B8u)
#define SELECT  ((void (*)(u32,u32,u32))0x0015DB34u)
#define GRID    ((void (*)(u32,u32))0x015F2A91u)
#define NATIVE_INDEX ((u32 (*)(void))0x015F8814u)
#define APPLY_INDEX ((void (*)(u32))0x015F8840u)

struct bank { u32 magic, count, size, sum; struct profile slots[26]; };
_Static_assert(BANK + sizeof(struct bank) <= MTA_RAM+0x3000u, "bank overlaps TLS");
_Static_assert(GAMMA+8192==0x0164FF00u, "ADRP boundary");
static volatile u32 second, loaded;
volatile u32 dial_selected,drawer,hud_down;
static volatile u8 wb_circle;
static volatile u32 painted;
#if LUT_TNCS == 59
static volatile u32 painted_auto_iso;
#endif
static int press_x,press_y;
/* Preserve all SD and v149 identities. Only the display order changes. */
#if LUT_TNCS == 59
enum { EXTRA=sizeof(builtin)/sizeof(*builtin) };
#else
enum { EXTRA=0 };
#endif
enum { SD_SLOTS=26, M9_SLOT=SD_SLOTS+1, STD_SLOT=M9_SLOT+1,
       BW_SLOT=STD_SLOT+9, GRADE_SLOTS=STD_SLOT+8+EXTRA };
static Grade grades[GRADE_SLOTS],draft;
#ifndef LUT_ISP_ONLY
static u8 edited[GRADE_SLOTS];
volatile u32 lut_live,lut_aux;
#endif
static u32 channel,control,panel_slot;
static volatile u32 grade_rev;
static volatile u32 pending_mix,mix_time;
static volatile u32 pending_video,pending_until;
extern void open_peak_settings(void);
extern void converter(u32,u32), live_apply(u32);
extern u32 slot_now(void);

/* Called from both v149's dial/first page and our paginated grid. Do not
 * change 015f0994 itself: other settings use it for a full refresh. */
void lut_refresh(void) {
#ifdef LUT_TNCS
    isp1_request(0);
#else
#ifdef LUT_ISP_V1
    if(isp1_bound()) {isp1_request(0);return;}
#elif defined(LUT_STOCK_RESTORE)
    if (stock_state!=STOCK_READY) return;
#endif
    u32 one=1;
    file_job((void (*)(u32 *))0x015F0994u,&one,4);
#endif
}

static void apply_grade(u32 s) {
#ifdef LUT_TNCS
    (void)s;
    isp1_request(1);
#else
#ifdef LUT_ISP_V1
    if(isp1_bound()) {isp1_request(1);return;}
#elif defined(LUT_STOCK_RESTORE)
    if (stock_state!=STOCK_READY) return;
#endif
    converter(0x69,s);live_apply(0);
#endif
}

static const struct profile *profile(u32 i) {
#if LUT_TNCS == 59
    if(i>SD_SLOTS) return &builtin[i-SD_SLOTS-1];
#endif
    return i ? &((const struct bank *)(BANK-VIEW))->slots[i-1] : (const struct profile *)PRIMARY;
}
static u32 custom_slot(u32 key) {
    if (key == 0x314C394Du) return 1;
#if LUT_TNCS == 59
    for(u32 j=0;j<EXTRA;j++) if(key==builtin[j].key)return SD_SLOTS+2+j;
#endif
    if ((key>>24)==0x6Cu) {
        static u32 last;
        u32 count=loaded,i=last;
        if(i && i<=count && profile(i)->key==key) return i+1;
        for (i=1; i<=count; ++i) if (profile(i)->key==key) {last=i;return i+1;}
    }
    return 0;
}
static u32 chosen(void) {return custom_slot(MARK);}
static const struct profile *grade_base(u32 n) {
    if(n<=M9_SLOT) return profile(n==M9_SLOT?0:n);
    if(n==STD_SLOT) return &std_record;
#if LUT_TNCS == 59
    if(n>=BW_SLOT)return &builtin[n-BW_SLOT];
#endif
    /* Native records stop at key; they have no SD label or inline matrix. */
    return (const struct profile *)(NATIVE_REC+(n-STD_SLOT-1)*112);
}
static u32 grade_slot(u32 key) {
    u32 n=custom_slot(key);
    if(n>SD_SLOTS+1)return BW_SLOT+(n-SD_SLOTS-2);
    if(n) return n==1?M9_SLOT:n-1;
    u32 i=(key>>24)-0x32u;
    if(i<8 && grade_base(STD_SLOT+1+i)->key==key) return STD_SLOT+1+i;
    return STD_SLOT;
}

/* Never accept card-supplied addresses, matrix sizes or executable data.
 * A zero count until publication also keeps the UI from reading a partial bank. */
static const u16 node[24]={2000,7983,13513,19673,23125,23441,23613,24563,25913,28125,
    29563,32925,34735,41233,51291,55819,57555,57679,59749,59885,60365,62165,62259,64843};
static int valid(const struct profile *p) {
    if ((p->key>>24)!=0x6Cu || p->mode!=40 || p->matrices || p->black || p->matrix || p->gamma) return 0;
    int last=-1;
    for (int i=0; i<24; ++i) {
        int h=node[i]+32*(signed char)p->rec[3*i+2];
        if (h<=last || h>65535) return 0;
        last=h;
    }
    u32 y=0;
    for (int i=72; i<88; ++i) y+=p->rec[i]+p->rec[i+1];
    return y==4095;
}
static volatile u32 attempts;
#ifndef LUT_GRADE
static volatile u32 resume_key;
#endif
#ifndef LUT_TNCS
static void restore_bank(void) {
    if (PAGE_NOW!=PHOTO_PAGE || MOVIE || MEM8(0xC14C76D2u)!=1 || ROLL()) return;
    u32 s=slot_now();
    if (s>4 || MEM32(VIEW+0x41464u)!=(0xEA000000u|((0x15DA604u-0x4146Cu)>>2))) return;
#ifndef LUT_ISP_V1
#ifdef LUT_STOCK_RESTORE
    extern void ext_tick_v(void);
    if (!stock_isp_resume(&stock_state,(u32)ext_tick_v)) return;
#else
    if (MEM32(0xC15147C8u)-1u<3 || MEM32(0xC14098A0u) || MEM32(0xC1513908u) ||
        MEM32(0xC14696E0u)==5 || MEM32(0xC1514764u)) return;
#endif
    resume_key=0;
#endif
    apply_grade(s);
}
#endif
void lut_load_bank(void) {
    u32 f[4]={0,0,0,0};
    struct bank *b=(struct bank *)BANK;
    if (loaded || attempts>=3) return;
    ++attempts;
    u32 error=1;
    if (file_open(f,"\\M1LUT.BIN",0)!=0) goto fail;
    u32 n=file_size(f);
    u32 off=0;
    if(n>=368 && n<=sizeof(*b)) while(off<n) {
        u32 len=n-off>512?512:n-off;
        f[3]=0;
        if(file_read(f,(void *)(BANK+off),len) || f[3]!=len) break;
        off+=len;
    }
    error=2;
    if (file_close(f) || !off || off!=n) goto fail;
    error=3;
    if (b->magic!=0x3141334Cu || !b->count || b->count>26 || b->size!=352 || n!=16+352*b->count) goto fail;
    u32 sum=0;
    for (u32 k=0; k<n; k+=4) sum+=MEM32(BANK+k);
    error=4;
    if (sum) goto fail;
    for (u32 i=0; i<b->count; ++i) {
        error=10+i;
        if (!valid(&b->slots[i])) goto fail;
        for (u32 j=0; j<i; ++j) if (b->slots[i].key==b->slots[j].key) goto fail;
    }
    dcache_drop(BANK-VIEW,BANK-VIEW+n-1);
    loaded=b->count;
    dev_log_begin("LUT");dev_log_u32(loaded);dev_log_end(0);
    if (chosen()<=1) return;
#ifdef LUT_TNCS
    isp1_request(1);
#elif defined(LUT_ISP_V1)
    /* The saved SD key can resolve to Standard before the card loads. Let
     * the worker wait for the photo page, even if live view is still off. */
    if(isp1_bound()) {isp1_request(1);return;}
    restore_bank();
#else
    /* The file worker can finish before live view. Retry on the existing
     * photo tick, never reselect a key after the user has moved on. */
    resume_key=MARK;
#endif
    return;
fail:
    dev_log_begin("LUT_ERR");dev_log_u32(error);dev_log_end(0);
}
/* Display: M9, native B&W, then SD 1..26. Storage: M9, SD, extras. */
static u32 grid_index(u32 i) {return !i?0:i<=EXTRA?SD_SLOTS+i:i-EXTRA;}
static u32 grid_pos(u32 i) {return !i?0:i>SD_SLOTS?i-SD_SLOTS:i+EXTRA;}
u32 lut_selected(void) {u32 n=chosen();return n?grid_pos(n-1)+1:0;}
u32 lut_entries(void) { return loaded+1+EXTRA; }
u32 lut_sheet(void) { return second+1; }

/* The author's setter stores one private word beside Standard. No custom
 * value is ever written into an official property or used as a UI index. */
u32 lut_set(u32 v) {
    u32 i=v-14u;
    if (i<=loaded || (i>SD_SLOTS && i<=SD_SLOTS+EXTRA)) { MARK=profile(i)->key; return 0; }
    return ((u32 (*)(u32))0x015E1010u)(v);
}
#ifndef LUT_ISP_ONLY
static int clamp(int n,int lo,int hi) {return n<lo?lo:n>hi?hi:n;}

/* CEQ angles are atan2(Cr,Cb), not RGB hue. Q5 coordinates between the
 * R,O,Y,G,C,B,M anchors at 109,139,171,232,289,351,412 degrees, wrapping to R. */
static void grade_nodes(u8 *out,const signed char *g,int mix) {
    static const u8 sector[]={171,188,205,0,19,21,22,28,35,48,56,69,75,93,124,137,142,143,148,149,150,155,155,163};
    int next=65536;
    for(int i=23;i>=0;i--) {
        int a=sector[i]>>5,b=a==COLORS-1?0:a+1,w=sector[i]&31;
        int adj[3];
        for(int k=0;k<3;k++) adj[k]=(g[3*a+k]*(32-w)+g[3*b+k]*w)*mix/20;
        u8 *p=out+3*i;
        p[0]=clamp(p[0]*(1600+adj[2])/1600,0,255);
        p[1]=clamp(p[1]*(640+adj[1])*(400+g[ALL_SAT]*mix)/256000,0,255);
        /* One turn code is 45/256 degrees. Limit against the next actual
         * node, including the closely spaced turns at the end of the ring. */
        int high=(next-1-node[i])>>5;
        int low=-((int)node[i]>>5);
        int turn=clamp((signed char)p[2]+adj[0]*8/45,low < -128?-128:low,high>127?127:high);
        p[2]=turn;next=node[i]+32*turn;
    }
}

static void mix_external(u8 *out,int strength) {
    for(int j=0;j<89;j++) {
        int hue=j<72 && j%3==2;
        int neutral=hue?0:j==88?127:128;
        int value=hue?(signed char)out[j]:out[j];
        out[j]=neutral+(value-neutral)*strength/20;
    }
    int sum=0;
    for(int j=72;j<88;j++) sum+=out[j]+out[j+1];
    for(int j=88;j>=72 && sum!=4095;j--) {
        int weight=(j==88 || j==72)?1:2;
        int diff=(4095-sum)/weight;
        if(diff>255-out[j]) diff=255-out[j];
        if(diff<-(int)out[j]) diff=-(int)out[j];
        out[j]+=diff;sum+=diff*weight;
    }
}
/* Two private records in the retired strip. Only SD looks fade the entire
 * table. For built-ins scale the edits, preserving their tone curve and black. */
static u32 blend(const struct profile *p,const signed char *g,int external) {
    u32 base=lut_live==0x15faa18u?0x15faab0u:0x15faa18u;
    u8 *out=(u8 *)(VIEW+base);
    for(int j=0;j<112;j++) out[j]=((const u8 *)p)[j];
    int strength=20+g[MIX];
    grade_nodes(out,g,external?20:strength);
    if(external && strength<20) mix_external(out,strength);
    dcache_drop(base,base+111);
    return base;
}
#endif
__attribute__((used)) static u32 lut_resolve(void) {
#ifdef LUT_STOCK_RESTORE
    if (stock_state!=STOCK_READY) return 0;
#endif
#if LUT_TNCS == 59
    /* Retired R3 curve: restore Standard without disturbing absent SD keys. */
    if(MARK==0x474f4c4du) MARK=0;
#endif
    u32 n=grade_slot(MARK),custom=n==BW_SLOT?2:n<=M9_SLOT;
    const struct profile *p=grade_base(n);
#ifdef LUT_GRADE
    if(isp1_prepare(p,grades[n-1],&grade_rev,n<=SD_SLOTS)) return custom;
#endif
#ifdef LUT_ISP_ONLY
    return 0; /* Never fall back to the old CEQ grid or M9 buffers. */
#else
    static u32 last_slot,last_rev;
    u32 live=custom?(u32)p:0;
    if(edited[n-1]) {
        u32 stamp=grade_rev;
        if(n==last_slot && stamp==last_rev) return custom;
        Grade snapshot;
        for(int i=0;i<TUNES;i++) snapshot[i]=grades[n-1][i];
        if(stamp==grade_rev) {
            live=blend(p,snapshot,n<=SD_SLOTS);
            last_slot=n;last_rev=stamp;
        } else last_slot=0;
    } else last_slot=0;
    lut_live=live;
    lut_aux=custom?live:0;
    return custom; /* Preserve native mode numbers in photos and playback. */
#endif
}
/* ISP setup depends on scratch values below its stack. Only use registers
 * in all three bridges. Hook the author's existing record readers. */
__asm__(
    ".text\n.balign 4\n.global lut_mode_v\nlut_mode_v:\n"
    "push {r0-r3,ip,lr}\n bl lut_resolve\n cmp r0,#1\n pop {r0-r3,ip,lr}\n"
#if LUT_TNCS == 59
    /* Read the factory style-4 mapping, keeping the v149 property at Standard. */
    "ldrhi r5,=0x52a59a\n ldrbhi r5,[r5,#4]\n"
#endif
    "moveq r5,#40\n bhs lm_done\n mov r0,#7\n b lm_next\n .ltorg\n"
    ".global lut_eq_v\nlut_eq_v:\n"
#ifdef LUT_GRADE
    "ldr ip,=isp1_active\n ldr ip,[ip]\n cmp ip,#0\n bne isp1_eq\n"
#endif
#ifdef LUT_ISP_ONLY
    "mov r0,r8\n b le_old\n"
#else
    "ldr ip,=lut_live\n ldr ip,[ip]\n cmp ip,#0\n beq 1f\n"
    "ldr r0,[ip,#104]\n cmp r0,r8\n bne 1f\n cmp r8,#0x28\n beq le_use\n"
    /* Scene slots and film rolls bypass lut_resolve; ignore stale edits there. */
    "ldr r0,=0xc09c3038\n ldr r0,[r0]\n cmp r0,#4\n bhi 1f\n"
#ifdef LUT_ISP_V1
    "ldr r0,=0xc1411090\n ldrb r0,[r0,#3]\n cmp r0,#0x52\n beq 1f\n"
#else
    /* Ended rolls retain their R tag. Match the v149 active-roll check. */
    "ldr r0,=0xc1411090\n ldrb r0,[r0,#3]\n cmp r0,#0x52\n bne 4f\n"
    "ldr r0,=0xc1411090\n ldr r0,[r0]\n tst r0,#3\n beq 4f\n tst r0,#0x7f0000\n bne 1f\n 4:\n"
#endif
    "cmp r8,#0\n bne le_use\n b lut_standard_v\n"
    "1: mov r0,r8\n b le_old\n"
    /* Standard already holds full-precision targets in r7. Only replace the
     * components changed by HSL. As in v149, the two planes have 16/8 nodes;
     * r1 walks source hue, followed by target luma, chroma and hue. */
    "lut_standard_v:\n ldr lr,=std_record\n add r1,r7,#0x9c\n mov r2,#16\n"
    "2: mov r3,r2\n"
    "3: ldrb r4,[ip],#1\n ldrb r5,[lr],#1\n cmp r4,r5\n"
    "lslne r4,r4,#2\n strne r4,[r1,r2,lsl #2]\n"
    "ldrb r4,[ip],#1\n ldrb r5,[lr],#1\n cmp r4,r5\n"
    "lslne r4,r4,#5\n strne r4,[r1,r2,lsl #3]\n"
    "ldrsb r4,[ip],#1\n ldrsb r5,[lr],#1\n cmp r4,r5\n"
    "ldrne r5,[r1]\n addne r4,r5,r4,lsl #5\n addne r6,r1,r2,lsl #3\n strne r4,[r6,r2,lsl #2]\n"
    "add r1,r1,#4\n subs r3,r3,#1\n bne 3b\n"
    "cmp r2,#16\n moveq r2,#8\n addeq r1,r7,#0x1f8\n beq 2b\n b le_standard\n"
#endif
#ifndef LUT_TNCS
    ".global lut_mat_v\nlut_mat_v:\n ldr r0,[r2,#0x44]\n cmp r0,#0x28\n bne lb_old\n"
#ifdef LUT_ISP_V1
    "ldr r3,=isp1_active\n ldr r3,[r3]\n cmp r3,#0\n beq 5f\n"
    "ldr r3,[r3]\n ldr ip,[r3,#104]\n cmp ip,#0x28\n beq lb_use\n b lb_old\n 5:\n"
#endif
#ifdef LUT_ISP_ONLY
    "b lb_old\n"
#else
    "ldr r3,=lut_aux\n ldr r3,[r3]\n cmp r3,#0\n beq lb_old\n b lb_use\n"
#endif
    ".global lut_gamma_v\nlut_gamma_v:\n ldr r0,[r5,#0x44]\n cmp r0,#0x28\n bne lg_old\n"
#ifdef LUT_ISP_V1
    /* MAIN v1 uses one immutable M9 table for both highlight selectors. */
    "ldr r0,=isp1_active\n ldr r0,[r0]\n cmp r0,#0\n beq 6f\n"
    "ldr r0,[r0]\n ldr ip,=0x164d1b0\n cmp r0,ip\n bne 6f\n"
    "ldr r0,[r5,#16]\n cmp r0,#5\n ldrne r0,=0xc0927000\n bxne lr\n 6:\n"
#endif
#ifdef LUT_ISP_ONLY
    "mov r0,#0\n b lg_use\n"
#else
    "ldr r0,=lut_aux\n ldr r0,[r0]\n cmp r0,#0\n ldrne r0,[r0,#100]\n b lg_use\n"
#endif
#endif
    ".ltorg\n"
);

static void ev_tick(void);
#ifdef EV_DIAL_ONLY
enum { EV_DRAG=0 };
#else
enum { EV_DRAG=1 };
#endif
static void ev_touch_poll(void);
static void action_tick(void);
__attribute__((noinline)) void lut_tick(void) {
    if(EV_DRAG && hud_down) ev_touch_poll();
    ev_tick();
    if(pending_mix || pending_video) action_tick();
#ifdef LUT_GRADE
    isp1_tick(sp_source);
#else
#ifdef LUT_STOCK_RESTORE
    /* Refresh even Standard or M9, using the current selection, not a stale SD key. */
    if (stock_state==STOCK_WAIT) restore_bank();
    else
#endif
    if(resume_key) {
        if(resume_key==MARK) restore_bank();
        else resume_key=0;
    }
#endif
    if (PAGE_NOW!=PHOTO_PAGE || MOVIE || (drawer==2 && panel_slot!=grade_slot(MARK))) {
        dial_selected=hud_down=painted=drawer=0;
        wb_circle=0;
        pending_mix=0;
    }
    if (second) {
        u32 p=PAGE_NOW;
        if (!p || MEM32(p)!=PANEL) second=0;
    }
}
static void repaint(void) {
    PRESS=0;
    CACHE=0;
    POST(0x015F6280u,15);
}
u32 lut_gesture(u32 xy) {
    u32 result=((u32 (*)(u32))0x015F37E1u)(xy);
    u32 n=MEM32(0xC142459Cu);
    if (result || n<2 || n>32) return result;
    u32 end=MEM32(0xC1424624u+(n-1)*16u);
    int x=(int)(end&65535)-(int)(xy&65535), y=(int)(end>>16)-(int)(xy>>16);
    int d=y<0?-y:y;
    return d>=52 && d>x && d>-x ? (y>0?0x400D7u:0x400D6u) : 0;
}
__attribute__((used)) static int lut_swipe(u32 event,u32 inside) {
    if (!inside || (event!=0x400D7u && event!=0x400D6u)) return 0;
    if(event==0x400D6u) {
        if(second>=1+(loaded+EXTRA)/9) return 1;
        second++;
    } else if(second) second--;
    else return 1;
    repaint();
    return 1;
}
__attribute__((used)) static int lut_tap(u32 i) {
    u32 active=chosen();
    if (!second && !active) return 0;
    u32 lock=MEM32(0xC15147C8u);
    if(i>8) return 1;
    if(second) {
        i+=(second-1)*9;
        if(i>=lut_entries()) return 1;
        i=grid_index(i);
    }
    if ((second && active==i+1) || DIAL()>4 ||
        (lock>=1 && lock<=3) || ROLL() || MOVIE) return 1;
    /* Same apply + file job as 015F8840; custom -> Standard must not be
     * mistaken for tapping the already selected Standard cell. */
    SELECT(0x69, second ? 14+i : (i?5+i:0),0);
    lut_refresh();
    MEM32(0x416D5D9Cu)=0;
    repaint();
    return 1;
}
__asm__(
    ".text\n.balign 4\n.global lut_swipe_v\nlut_swipe_v:\n"
    "mov r0,r5\n mov r1,r7\n bl lut_swipe\n cmp r0,#0\n bne l_done\n add r0,r6,#9\n b l_swipe_next\n"
    ".global lut_tap_v\nlut_tap_v:\n sub r4,r0,#1\n push {r0,r1}\n mov r0,r4\n bl lut_tap\n"
    "cmp r0,#0\n pop {r0,r1}\n bne l_done\n b l_tap_next\n"
);

/* Draw only on the current author canvas, never the live image. */
extern void osd_fill_rows(volatile u8 *,u32,u32,u8);
static void rect(volatile u8 *fb,u32 x,u32 y,u32 w,u32 h,u8 color) {
    if(x>=720 || y>=480 || w>720-x || h>480-y) return;
    osd_fill_rows(fb+y*720+x,w,h,color);
}
static void label(volatile u8 *fb,u32 x,u32 y,u32 i) {
    const u8 *data=i==99?(const u8 *)0x15fa5b0u:(const u8 *)profile(i)+132;
    static const u8 ink[]={0xDB,0xBB,0x86,0x16};
    u32 step=i?1:2;
    fb+=y*720+x;
    for(u32 row=0;row<20;row++,fb+=720) {
        for(u32 col=0;col<88;col+=8/step) {
            u32 bits=*data++;
            for(u32 j=col;bits;j++,bits>>=step) {
                u32 v=i?(bits&1)*3:bits&3;
                if(v) fb[j]=ink[v];
            }
        }
    }
}
/* v149 increments MADE in exposure() and assigns SAVING once per photo,
 * not once per file. RAW+JPEG, timer and touch shots use the same pair. */
#define MADE MEM32(0x416d69e0u)
#define SAVING MEM32(0x416d3d6cu)
const char lut_index_file[]="\\M1LUT.IDX";
#if LUT_TNCS == 59
enum { RECENT=64 };
#else
enum { RECENT=8 };
#endif
static volatile u32 pending[RECENT][2],head,tail;
static volatile u32 shot_keys[RECENT],pb_id,pb_key;
/* Look through flushed entries too. Read the key twice: the producer
 * invalidates it before reusing a slot. */
static u32 recent_key(u32 id) {
    u32 h=head;
    for(u32 n=0;n<RECENT && h;n++) {
        u32 i=--h%RECENT,key=pending[i][1];
        if(pending[i][0]==id && key==pending[i][1]) return key;
    }
    return 0;
}
void lut_exposure(void) {
    u32 key=MARK;
#ifdef LUT_GRADE
    key=isp1_exposure_key(key);
#elif defined(LUT_STOCK_RESTORE)
    if (stock_state!=STOCK_READY) key=0;
#endif
    shot_keys[MADE%RECENT]=custom_slot(key) && !ROLL()?key:0;
    ((void (*)(void))0x15dede0u)();
}
static int retry_bank(void) {return !loaded && attempts && attempts<3;}
int lut_pending(void) {return head!=tail || retry_bank();}
void lut_flush(void) {
    if(head==tail && retry_bank() && !MOVIE) lut_load_bank();
    /* Consume only the snapshot, including both sides of a ring wrap. */
    u32 t=tail,end=head;
    while(t!=end) {
        u32 n=end-t;
        if(n>RECENT-t%RECENT) n=RECENT-t%RECENT;
        if(dev_sd_append_log(lut_index_file,(const void *)pending[t%RECENT],8*n)<=0) break;
        t+=n;tail=t;
    }
}
void lut_closed(u32 ok,u32 jpg) {
    /* Snapshot the file and exposure before v149 can yield to another shot. */
    u32 n=SAVING,key=shot_keys[n%RECENT],id=0;
    if(ok && jpg && key && MADE-n-1<RECENT)
        id=photo_id((const volatile u8 *)0xc14038d4u,(const volatile u8 *)0xc14093f0u);
    else key=0;
    ((void (*)(u32,u32))0x15e6f35u)(ok,jpg);
    u32 h=head;
    if(!key || h-tail>=RECENT) return;
    pending[h%RECENT][1]=0;
    pending[h%RECENT][0]=id;
    pending[h%RECENT][1]=key;
    head=h+1;
}
__attribute__((used)) static u32 lut_read(u32 mode,const u8 *path,u32 bytes) {
#if LUT_TNCS == 59
    extern u32 playback_native(u32,u32);
    if(mode==38) {pb_id=0;pb_key=builtin[0].key;return 9;}
    if(mode!=40) return playback_native(mode,bytes);
#else
    if(mode!=40) return ((u32 (*)(u32))0x15e0e70u)(mode);
#endif
    u32 id=photo_id(path+6,path+15),key=recent_key(id);
    if(!key) key=disk_key(id,lut_index_file);
    pb_id=id;pb_key=key;
    return 9;
}
static u32 pb_slot(void) {
    u32 slot=custom_slot(pb_key?pb_key:recent_key(pb_id));
    return slot?slot-1:99;
}
__asm__(".text\n.balign 4\n.global lut_read_v\nlut_read_v:\n mov r1,r6\n ldr r2,[sp,#0x24]\n b lut_read\n");
#if LUT_TNCS == 59
/* v149 shifts the stamp by five. Its index occupies bits 9..24, leaving
 * 25..29 for the resolved slot. A late JPEG close or bank load repaints. */
u32 playback_stamp(void) {
    u32 mode=((u32 (*)(void))0x15f0680u)();
    if(mode!=9) return mode;
    u32 slot=pb_slot();
    return slot==99?9:9|((slot+1)<<20);
}
#endif
u32 playback_lut_label(void) {
    u32 n=((u32 (*)(void))0x15f0680u)();
    if(n!=9) return n;
    volatile u8 *p=(volatile u8 *)FRAME;
    if((u32)p>=0x431b3800u && (u32)p<=0x43345800u && !(((u32)p-0x431b3800u)%0x64800u)) {
        rect(p,56,356,110,30,0xdb);rect(p,56,356,10,30,0xde);
        label(p,71,361,pb_slot());
    }
    return 9;
}
/* v149 keeps the date origin in r6. Skip its native label only for custom LUTs. */
__asm__(".text\n.balign 4\n.global playback_label_v\nplayback_label_v:\n"
        "push {ip,lr}\n bl playback_lut_label\n pop {ip,lr}\n"
        "cmp r0,#9\n moveq r6,#182\n moveq r0,#0\n bx lr\n");
static void indicator(volatile u8 *p) {
    rect(p,315,186,16,108,0x16);
    u32 pages=2+(loaded+EXTRA)/9;
    for(u32 j=0;j<pages;j++) rect(p,320,243-pages*10+j*20,5,14,j==second?0xE3:0x57);
    for(u32 k=0;k<6;k++) {
        if(second) {rect(p,321-k,188+k,3,2,0xBB);rect(p,321+k,188+k,3,2,0xBB);}
        if(second+1<pages) {rect(p,321-k,291-k,3,2,0xBB);rect(p,321+k,291-k,3,2,0xBB);}
    }
}
void lut_cell(u32 i,u32 selected) {
    if(i>8) return;
    u32 n=chosen();
    volatile u8 *p=(volatile u8 *)FRAME;
    if (!second) GRID(i,n?9:selected);
    if ((u32)p<0x431B3800u || (u32)p>0x43345800u || ((u32)p-0x431B3800u)%0x64800u) return;
    if (!i) indicator(p);
    if (!second) return;
    u32 index=(second-1)*9+i;
    if(index>=lut_entries()) return;
    index=grid_index(index);
    u32 x=348+128*(i%3),y=26+160*(i/3);
    if (n==index+1) rect(p,x-6,y-6,116,116,0xE3);
    rect(p,x-3,y-3,110,110,0x16);
    rect(p,x,y,104,104,0xDB);
    rect(p,x,y,104,7,0xDE);
    rect(p,x+10,y+16,12,3,0xDE);
    label(p,x+8,y+40,index);
    rect(p,x+10,y+85,83,1,0xB9);
    for(u32 a=0;a<=i;++a) rect(p,x+10+a*9,y+91,6,4,0x35);
}
/* The nine native IDs are still the only indices allowed in v149's image
 * cache and film-roll tables. A separate logical ID is used by the live
 * HUD dirty check, the swipe selector and the commit comparison. */
static int strip_ok(void) {
    return !MOVIE && MEM32(0xC09C3038u)<=4 && !ROLL();
}
__attribute__((noinline)) u32 lut_index(void) {
    u32 n=chosen();
    if (n && strip_ok()) return 8+n;
    u32 i=NATIVE_INDEX();
    return i<=8 ? i : 0;
}
static u32 advance(u32 i,u32 dir) {
    u32 last=strip_ok()?9+loaded+EXTRA:8;
    if(i>=9)i=9+grid_pos(i-9);
    i=dir==1 ? (i>=last ? 0:i+1) : (i ? i-1:last);
    return i>=9?9+grid_index(i-9):i;
}
u32 lut_next(u32 dir) { return advance(lut_index(),dir); }

static int photo_page_active(void) {
    return PAGE_NOW==PHOTO_PAGE && !MOVIE && !MEM32(0xC1424B10u) &&
        !MEM32(0xC15147B4u) && !MEM32(0xC15147B8u) && !MEM8(0xC1514787u) &&
        MEM32(0xC15147C0u)!=2 && !MEM32(0xC151475Cu);
}

/* Use the photo page's display state, not the sensor/peaking readiness. */
static int hud_visible(void) {
    return photo_page_active() && !MEM32(0xC1514764u) && MEM32(0xC09C306Cu)==1;
}
int lut_live_view(void) {
    /* The committed photo HUD is authoritative. Zoom uses its own plane. */
    if((painted&128) && !MEM32(0xc1514764u)) return hud_visible()?2:0;
    return photo_page_active() && MEM8(0xC14C76D2u) && MEM8(0xC1513614u) &&
        !MEM8(0xC14C8DCCu) && MEM8(0xC09B7EE8u) && (s32)MEM32(0xC1513908u)<=0 &&
        (MEM32(0x416D6C2Cu)==1 || MEM32(0xC09C306Cu)==1);
}

/* Leave the camera's aspect-specific source and destination intact. */
void hud_window(u16 *p) {
    if(PAGE_NOW!=PHOTO_PAGE || MOVIE) ((void (*)(u16 *))0x15faef4u)(p);
}
void hud_zoom_window(u16 *p) {
    if(PAGE_NOW!=PHOTO_PAGE || MOVIE) ((void (*)(u16 *))0x15faf70u)(p);
}
#if LUT_TNCS == 59
/* Only crop the live LCD source after native aspect handling. The saved
 * uncropped descriptor at C150B39C is also used to restore zoom zero. */
void zoom_window(u16 *p) {
    ((void (*)(u16 *))0x15e8554u)(p);
    if(!digital_zoom || ((u8 *)p)[0x83] || MEM8(0xc150b2d8u)!=5 || !hud_visible() ||
       MEM8(0xc14c8dccu) || (s32)MEM32(0xc1513908u)>0) return;
    u32 z=photo_zoom();
    if(!z)return;
    u16 *src=p+0x68/2;
    u32 w=(2*src[0]/(z+2))&~1u,h=(2*src[1]/(z+2))&~1u;
    if(!w || !h || src[2]+src[0]>65535u || src[3]+src[1]>65535u)return;
    src[2]+=((src[0]-w)/2)&~1u;src[3]+=((src[1]-h)/2)&~1u;
    src[0]=w;src[1]=h;
}
static u32 quick_row;
u32 album_native;
#endif
enum { FILM=1, APERTURE, SPEED, EV, ISO, RATIO, SIZE, FORMAT, FLASH, VIDEO, FOCUS,
       PEAK_HIT, ASSIST, WB=15, CONSUMED, TOP_HIT=72, TAP_RADIUS=28, BOTTOM_TEXT=447, TOUCH_TOP=416 };
/* Half-open hit regions. PEAK_HIT is a command, never a dial selection. */
static const struct cell {u16 left,right,top,bottom;} cells[]={
#if LUT_TNCS == 59
    [FILM]={70,202,0,TOP_HIT}, [FLASH]={202,254,0,TOP_HIT}, [ASSIST]={254,306,0,TOP_HIT},
#else
    [FILM]={70,216,0,TOP_HIT}, [FLASH]={216,276,0,TOP_HIT},
#endif
    [VIDEO]={306,398,0,TOP_HIT}, [RATIO]={398,458,0,30}, [SIZE]={398,458,30,TOP_HIT},
    [FORMAT]={458,516,0,TOP_HIT}, [FOCUS]={516,574,0,TOP_HIT}, [PEAK_HIT]={574,652,0,TOP_HIT},
    [APERTURE]={60,170,TOUCH_TOP,480}, [SPEED]={170,300,TOUCH_TOP,480},
    [EV]={300,410,TOUCH_TOP,480}, [ISO]={410,526,TOUCH_TOP,480}, [WB]={526,636,TOUCH_TOP,480}
};
static u32 field(int x,int y) {
    for(u32 i=FILM;i<sizeof(cells)/sizeof(*cells);i++) {
        const struct cell *c=cells+i;
        if(x>=c->left && x<c->right && y>=c->top && y<c->bottom) return i;
    }
    /* Status icons have no action. Misses in the header must not move AF. */
    return (u32)y<TOP_HIT && (u32)x<720 ? CONSUMED:0;
}

extern u32 get_prop(u32);
extern void hud_text(int,int,const char *,int,int);
extern void hud_center(int,int,const char *,int,int);
extern void hud_label(volatile u8 *,int,int,const char *,int);
static void bottom_text(int x,const char *s,int end) {
    hud_text(x,BOTTOM_TEXT,s,end,0);
}
static volatile u32 revision;
static u32 ev_last,ev_live;
static u8 ev_mode,ev_dirty;
enum { EV_COMPENSATION=32, EV_SLIDING, EV_SHIFT=26, EV_STEP_PX=12, EV_TIMEOUT=12000 };
static volatile struct {
    u32 serial,queued,started,xy;
    u8 mode,origin,panel;
} ev_touch;

static int ev_index(void) {
    u32 value=get_prop(0x12);
    for(int i=0;i<31;i++) if(MEM32(0x619d54u+4*i)==value) return i;
    return -1;
}
static void ev_tick(void) {
    if(!ev_mode) return;
    if(ev_mode!=MEM32(0xc09c3038u) || MOVIE) {ev_mode=0;return;}
    u32 now=now_ms();
    if(PAGE_NOW!=PHOTO_PAGE || ((!EV_DRAG || hud_down!=EV) && now-ev_last>=400)) {
        ev_mode=0;
        ((void (*)(u32))0x15ca80u)(0x12);
    } else if(ev_dirty && now-ev_live>=100) {
        ev_live=now;ev_dirty=0;
        ((void (*)(u32))0x15a5b0u)(0x12);
    }
}
static int ev_available(u32 mode) {
    return mode-1<3 && !MEM32(0xc14098a0u) && MEM32(0xc15147c8u)-1u>=3 && strip_ok();
}
/* Dial and touch both use the camera's irregular property table. A fast
 * swipe sets just the target, never a burst of intermediate dial steps. */
static void ev_set(int i) {
    u32 mode=MEM32(0xc09c3038u);
    if((u32)i>=31 || !ev_available(mode)) return;
    u32 value=MEM32(0x619d54u+4*i);
    if(get_prop(0x12)==value) return;
    ((void (*)(u32,u32))0x15a7e0u)(0x12,value);
    if(get_prop(0x12)!=value) return;
    MEM32(0xc09b7ef4u)=i;
    ev_last=now_ms();
    if(ev_mode!=mode) ev_live=ev_last-100;
    ev_mode=mode;ev_dirty=1;revision++;
    ev_tick();
}
static void ev_step(u32 delta) {
    int i=ev_index();
    if(i>=0) ev_set(i+(delta==1?-1:1));
}

static u32 ev_begin(void) {
    u32 mode=MEM32(0xc09c3038u),fingers=MEM8(0xc1469c5au);
    if(!ev_available(mode) || fingers>1) return CONSUMED;
    int origin=ev_index();
    if(origin<0) return CONSUMED;
    ev_touch.serial=(ev_touch.serial+2)|1u;
    ev_touch.queued=0;
    ev_touch.started=now_ms();
    ev_touch.xy=press_x|((u32)press_y<<16);
    ev_touch.mode=mode;ev_touch.origin=origin;ev_touch.panel=fingers==1;
    return EV;
}

static void ev_move(u32 id,int x,int y) {
    int up=id==0x400d1,sliding=dial_selected==EV;
    u32 n=MEM8(0xc1469c5au),mode=MEM32(0xc09c3038u);
    if(id>=0x400da || id==0x400d6 || id==0x400d7 || n>1 || drawer ||
       mode!=ev_touch.mode || !hud_visible() || !ev_available(mode) ||
       now_ms()-ev_touch.started>=EV_TIMEOUT) goto cancel;
    if(id==0x400d2 || id==0x400d5) return;

    /* A slow swipe's UP can contain its midpoint. A quick flick can also
     * repeat DOWN on release. Prefer the panel's last single-finger sample. */
    if(ev_touch.panel && !n && up && MEM16(0xc1469c58u)==1 &&
       MEM16(0xc1469c5eu)<720 && MEM16(0xc1469c60u)<480) {
        x=MEM16(0xc1469c5eu);y=MEM16(0xc1469c60u);
    } else if(up && sliding) {
        hud_down=0;return;
    } else if(ev_touch.panel && n==1 && !up) {
        x=MEM16(0xc1469c4eu);y=MEM16(0xc1469c50u);
    }
    if((u32)x<720 && (u32)y<480 && (x || y)) {
        ev_touch.xy=x|((u32)y<<16);
        int dx=x-press_x,dy=y-press_y;
        int w=dx<0?-dx:dx,h=dy<0?-dy:dy;
        if(h>64 || (!sliding && h>=EV_STEP_PX && h>=w)) goto cancel;
        if(sliding || w>=EV_STEP_PX) {
            int i=ev_touch.origin+dx/EV_STEP_PX;
            dial_selected=EV;
            ev_set(i<0?0:i>30?30:i);
        }
    }
    if(up) {hud_down=0;dial_selected=EV;}
    return;
cancel:
    hud_down=up?0:CONSUMED;dial_selected=0;
}

/* Slow motion need not emit DRAG at all. Coalesce into one GUI job and
 * sample there so a delayed callback cannot apply an old finger position. */
static void ev_sample(u32 *arg) {
    if(*arg!=ev_touch.queued) return;
    ev_touch.queued=0;
    if(hud_down==EV && *arg==ev_touch.serial) ev_move(0x400d3,-1,-1);
}
static void ev_touch_poll(void) {
    if(hud_down!=EV || ev_touch.queued) return;
    u32 ticket=ev_touch.serial,n=MEM8(0xc1469c5au);
    if(now_ms()-ev_touch.started<EV_TIMEOUT && n<=1 &&
       (!ev_touch.panel || !n || ev_touch.xy==(MEM16(0xc1469c4eu)|((u32)MEM16(0xc1469c50u)<<16)))) return;
    ev_touch.queued=ticket;
    if(((s32 (*)(void (*)(u32 *),u32 *,u32))0x254e8u)(ev_sample,&ticket,4)) ev_touch.queued=0;
}
#ifdef LENSLESS_FOCUS
/* 131228 clears the lens-present byte. 15B52C then masks both AF modes
 * even though the dial's static table still permits them. Never spoof a lens. */
static int lensless_focus(void) {return !MEM8(0xc09b7eebu);}
#endif
static int can_change(u32 prop,u32 value) {
#ifdef LENSLESS_FOCUS
    if(prop==9 && value<2 && lensless_focus())
        return !(value && get_prop(0x15)) && ((int (*)(u32,u32))0x159950u)(prop,value)!=0;
#endif
    return ((int (*)(u32,u32))0x1597ecu)(prop,value)!=0;
}
static void apply_setting(u32 prop,u32 value) {
    u32 now=now_ms();
    if((pending_until && (s32)(pending_until-now)>0) || MEM32(0xC14098A0u) ||
       MEM32(0xC15147C8u)-1u<3 || MOVIE || ROLL() || get_prop(prop)==value || !can_change(prop,value)) return;
    pending_until=now+600;
    if(prop==9 || prop==11) {
        /* Follow the native quick-panel focus sequence (12BE70). */
        ((void (*)(u32))0x13b168u)(1);
        if(prop==11) {
            ((void (*)(void))0x15e980u)();
            if(MEM32(0xc09b972cu)==~0u) MEM32(0xc09b972cu)=get_prop(10);
        } else ((void (*)(void))0x15e9b8u)();
    }
    SELECT(prop,value,0);
    if(prop==11 && get_prop(13)) SELECT(13,0,0);
    revision++;
}
/* 0x18 is a non-linear index. Zero delta restores AWB without losing the K slot. */
static void wb_step(u32 delta) {
    u32 mode=get_prop(6),i=get_prop(0x18);
    if(!strip_ok() || MEM32(0xc14098a0u) || MEM32(0xc15147c8u)-1<3) return;
    if(!delta) {
        if(mode && can_change(6,0)) {SELECT(6,0,0);revision++;}
        return;
    }
    if(mode>5 || i>54) return;
    if(mode!=5) {
        if(!can_change(6,5)) return;
        if(!i)i=36; /* Factory slot zero is 2000 K; start from daylight. */
        SELECT(6,5,0);
        if(get_prop(6)!=5)return;
        revision++;
    }
    if(i-delta<=54)i-=delta;
    if(i!=get_prop(0x18) && can_change(0x18,i)) {SELECT(0x18,i,0);revision++;}
}
static void wb_label(void) {
    static const char *const names[]={"AWB","SUN","SHADE","CLOUD","BULB"};
    u32 mode=get_prop(6),i=get_prop(0x18);
    const char *name=mode<5?names[mode]:"--";
    char k[7];
    if(mode==5 && i<55) {
        const char *s=((const char *const *)0x61ae24u)[i];
        unsigned n=0;
        while(n<5 && s[n]>='0' && s[n]<='9'){k[n]=s[n];n++;}
        k[n++]='K';k[n]=0;name=k;
    }
    hud_center(cells[WB].left,BOTTOM_TEXT,name,cells[WB].right,0);
}
static u32 focus_mode(void) {return get_prop(11)==1?2:get_prop(9);}
static void focus_step(u32 delta) {
    u32 mode=focus_mode();
    if(mode>2) return;
#ifdef LENSLESS_FOCUS
    if(!MEM32(0xc15147b0u) && !lensless_focus()) return;
#else
    if(!MEM32(0xc15147b0u)) return;
#endif
    for(int j=0;j<2;j++) {
        mode=(mode+(delta==1?1:2))%3;
        u32 prop=mode==2?11:9,value=mode==2?1:mode;
        if(can_change(prop,value)) {apply_setting(prop,value);return;}
    }
}
#if LUT_TNCS == 59
int ratio_select(u32 i) {
    static const u8 code[]={0,2,1,3};
    if(i>=ratio_count() || get_prop(8) || !strip_ok() || MEM32(0xC14098A0u) || MEM32(0xC15147C8u)-1u<3)return 0;
    u32 prop=i<4?code[i]:0;
    if(get_prop(3)!=prop) {
        if(!can_change(3,prop) || (pending_until && (s32)(pending_until-now_ms())>0))return 0;
        apply_setting(3,prop);
    }
    ratio_choice=i<4?0:i;revision++;return 1;
}
#endif
static void photo_step(u32 f,u32 delta) {
#if LUT_TNCS == 59
    if(f==RATIO) {
        u32 n=ratio_count(),i=ratio_active();
        for(u32 j=1;j<n;j++)if(ratio_select((i+(delta==1?j:n-j))%n))break;
        return;
    }
#endif
    /* Property, count, then only codes present on the camera's pages. */
    static const u8 values[][11]={{3,4,0,2,1,3},{2,6,0,2,3,5,6,7},{8,3,0,1,2},
        {14,4,0,1,2,3},{0x66,9,0,4,5,6,7,8,9,10,11}};
    const u8 *v=values[f-6];
    u32 prop=v[0],n=v[1],cur=f==10 && pending_video?pending_video-1:get_prop(prop),k=0;
    if(f<=7 && get_prop(8)!=0) return;
    while(k<n && v[2+k]!=cur) k++;
    if(k==n) return;
    for(u32 j=1;j<n;j++) {
        k=delta==1?(k+1==n?0:k+1):(k?k-1:n-1);
        u32 next=v[2+k];
#if LUT_TNCS == 59
        /* A card may still open in format 4. Permit leaving it in either direction. */
        if(f==VIDEO && next==4)continue;
#endif
        if(can_change(prop,next)) {
            if(f==10) {pending_video=next+1;revision++;action_tick();}
            else apply_setting(prop,next);
            break;
        }
    }
}

enum { POP_W=352, POP_X=720-POP_W, POP_Y=72, POP_H=344, STEP=48, QUIET_MS=150,
       RESET=26, DONE=27, COLOR=28, ROW=COLOR+COLORS, GRADE_DIAL=12 };
/* Fill exactly one pillar of the centered 4:3 preview. Only the hit area extends inward. */
enum { TAB_W=(720-480*4/3)/2, TAB_H=80, SLOPE=12, TAB_BG=0x35,
       FILTER_Y=120, DATE_Y=240, DATE_X=632, HIT_W=72, HIT_H=96, RELEASE_PAD=10 };
enum { QUICK_Y=360, QUICK_X=480, QUICK_TOP=184, QUICK_H=72,
       QUICK_TAB=50, QUICK_FIRST=51, QUICK_DIAL=14 };
#if LUT_TNCS == 59
_Static_assert(QUICK_Y+HIT_H/2<=TOUCH_TOP && QUICK_TOP+3*QUICK_H<=400,"quick panel overlaps HUD");
static void quick_step(u32 delta) {
    if(quick_row==0) {
        u32 z=digital_zoom-delta;
        if(z>ZOOM_LIMIT || get_prop(8) || ROLL() || MEM8(0xc150b2d8u)!=5 ||
           MEM32(0xc14098a0u) || MEM32(0xc15147c8u)-1u<3) return;
        digital_zoom=z;
        /* Already on the GUI thread. Reapply the uncropped LCD descriptor now. */
        ((void (*)(void))0x15f3c64u)();
    } else if(quick_row==1) album_native=delta==~0u;
    else {
        u32 v=get_prop(0x80)-delta;
        if(v>6)return;
        SELECT(0x80,v,0);
    }
    revision++;
}
#endif
_Static_assert(FILTER_Y+HIT_H/2<=168 && FILTER_Y-HIT_H/2>=TOP_HIT, "filter overlaps DATE or HUD");
static int tab_hit(int x,int y,int edge,int cy,int pad) {
    return (u32)x-(edge-HIT_W-pad)<(u32)(HIT_W+pad) &&
           (u32)y-(cy-HIT_H/2-pad)<(u32)(HIT_H+2*pad);
}
static int tune_index(int row) {return row<3?(int)channel*3+row:ALL_SAT+row-3;}

static void adjust_mix(int delta) {
    u32 n=grade_slot(MARK);
    if(n!=panel_slot || !strip_ok()) return;
    signed char *old=pending_mix==n?draft:grades[n-1];
    int k=tune_index(control);
    int v=old[k]+delta;
    if(delta && (v < (control==2?-15:-20) || v > (control==2?15:control==4?0:20))) return;
    pending_mix=0;
    for(int j=0;j<TUNES;j++) draft[j]=delta?old[j]:0;
    if(delta) draft[k]=v;
    mix_time=now_ms();pending_mix=n;revision++;
}

static u32 popup_hit(int x,int y) {
    x-=POP_X;y-=POP_Y;
    if((u32)x>=POP_W || (u32)y>=POP_H) return 0;
    if(y<STEP) return x>=276?DONE:x>=156?RESET:25;
    x-=8;
    if((u32)x>=STEP*COLORS || y>=7*STEP) return 25;
    if(y<2*STEP) return COLOR+x/STEP;
    return ROW+3*(y/STEP-2)+(x<124?1:x<180?0:x<280?1:2);
}
static void popup_tap(u32 hit) {
    if(hit==DONE) {
        if(pending_mix) mix_time=now_ms()-QUIET_MS;
        drawer=dial_selected=0;return;
    }
    dial_selected=GRADE_DIAL;
    if(hit==RESET) adjust_mix(0);
    if(hit>=COLOR && hit<ROW) {channel=hit-COLOR;if(control>2) control=0;}
    if(hit>=ROW) {
        control=(hit-ROW)/3;
        int d=(int)((hit-ROW)%3)-1;
        if(d) adjust_mix(d);
    }
    revision++;
}
/* Review flags can outlive automatic playback. Use the live HUD and shutter state. */
static void action_tick(void) {
    if(!hud_visible()) {pending_mix=pending_video=0;return;}
    if(pending_video) {
        if(pending_until && (s32)(pending_until-now_ms())>0) return;
        u32 v=pending_video-1;
        pending_video=0;revision++;
        apply_setting(0x66,v);
        return;
    }
    u32 n=pending_mix;
    /* Show dial steps immediately, but only rebuild the ISP after a quiet interval. */
    u32 stamp=mix_time,age=now_ms()-stamp;
    if(age<QUIET_MS) return;
    u32 key=MARK;
    if(age>1500 || n!=grade_slot(key) || !strip_ok()) {pending_mix=0;revision++;return;}
    if(MEM32(0xc14098a0u) || !MEM8(0xc09b7ee8u) || !painted) return;
    u32 s=slot_now();if(s>4) return;
    signed char *g=grades[n-1];
    /* Keep the transfer from input to the periodic task short. Firmware
     * calls and any expensive colour math stay outside the critical section. */
    dis_dsp();
    if(n!=pending_mix || stamp!=mix_time || MARK!=key) {ena_dsp();return;}
    int changed=0,any=0;
    for(int i=0;i<TUNES;i++) {
        changed|=g[i]!=draft[i];g[i]=draft[i];
        if(i!=MIX) any|=draft[i];
    }
    pending_mix=0;
#ifdef LUT_ISP_ONLY
    (void)any; /* The composer reads the entire grade, including MIX. */
#else
    edited[n-1]=n<=SD_SLOTS ? (any || g[MIX]) : (any && g[MIX]!=-20);
#endif
    if(changed) grade_rev++;
    ena_dsp();
    if(!changed) return;
    apply_grade(s);
}
/* Own the entire gesture: v149 interprets even a stationary release as a step. */
int lut_input(const u32 *msg,int x,int y) {
    u32 id=msg[2];
    if(id==0x10030 || id==0x10032) {
#ifdef LUT_GRADE
        if(id==0x10032) isp1_press(sp_source);
#endif
        if(sp_on) revision++;
        dev_log_begin(id==0x10030?"HALF":"SHOT");
        dev_log_u32(sp_frames);
        dev_log_str(" on=");dev_log_u32(sp_on);
        dev_log_str(" state=");dev_log_u32(sp_state);dev_log_end(0);
    }
    if(id==0x3a) {pending_until=0;revision++;}
    /* Keep Q's hold/release paired with its press, even if S1 deselects WB. */
    if(id-0x10054u<3u) {
        if(wb_circle) {
            if(id==0x10055) wb_circle=0;
            return 1;
        }
        if(id==0x10054 && dial_selected==WB && !drawer && hud_visible() && strip_ok()) {
            wb_circle=1;wb_step(0);return 1;
        }
    }
    if (id==0x200C0 || (id>>8)==0x100) {
        pending_mix=0;
        if(id==0x200C0 || id==0x10032) pending_video=0;
        dial_selected=drawer=0;
        if(hud_down) hud_down=CONSUMED;
        return 0;
    }
    if (id!=0x200C1 && id-0x400D0u>11u) return 0;
    u32 down=hud_down;
    if(EV_DRAG && down==EV && id!=0x400D0) {
        if(id!=0x200C1) ev_move(id,x,y);
        return 1;
    }
    if(id>=0x400D1) {
        if(!down) return 0;
        /* The panel calls even an 11 px slip a flick, and reports a double
         * tap when switching nearby buttons. Track displacement from D0,
         * including intermediate drags: D1 alone can be stale. */
        if(down<CONSUMED) {
            int dx=x-press_x,dy=y-press_y;
            int missing=id==0x400D1 && ((!x && !y) || (x==-1 && y==-1));
            if(id!=0x400D2 && id!=0x400D5 && !missing &&
               (id>=0x400DA || (u32)x>=720 || (u32)y>=480 || dx*dx+dy*dy>TAP_RADIUS*TAP_RADIUS))
                down=CONSUMED;
        } else if(id!=0x400D1 && id!=0x400D3) down=CONSUMED;
        if(id!=0x400D1) {hud_down=down;return 1;}
        hud_down=0;
        if(down==CONSUMED || !hud_visible()) return 1;
        if(down<CONSUMED) {
            u32 mode=MEM32(0xC09C3038u);
            /* Mode masks, low nibble first: F=A/M, S=S/M, EV=P/A/S, ISO=P/A/S/M. */
            if(down==PEAK_HIT) {if(sp_ready) open_peak_settings();}
#if LUT_TNCS == 59
            else if(down==ASSIST) {assist_toggle();dial_selected=ASSIST;}
#endif
            else if(down==WB) {
                if(strip_ok()) {
                    if(dial_selected==WB)wb_step(0);
                    dial_selected=WB;
                }
            }
            else if(down==FILM?strip_ok():down>=RATIO || (mode-1<4 &&
                    ((0x0fu & (0xF7CAu>>((down-2)*4))) & (1u<<(mode-1))))) dial_selected=down;
            return 1;
        }
    }
    if(id==0x400D0 && !hud_visible()) {hud_down=dial_selected=0;return 0;}
    if(id==0x400D0 || id==0x400D1) {
        /* A modal panel owns the whole right edge, including the hidden DATE handle. */
        int edge=drawer==2?POP_X:720,date_edge=drawer==1?DATE_X:720;
        u32 side=0;
        if(tab_hit(x,y,edge,FILTER_Y,0)) side=24;
        else if(drawer==2) side=popup_hit(x,y);
#if LUT_TNCS == 59
        else if(tab_hit(x,y,drawer==3?QUICK_X:720,QUICK_Y,0)) side=QUICK_TAB;
        else if(drawer==3) {
            if((u32)x-QUICK_X<720-QUICK_X && (u32)y-QUICK_TOP<3*QUICK_H)
                side=QUICK_FIRST+(y-QUICK_TOP)/QUICK_H;
        }
#endif
        else if(tab_hit(x,y,date_edge,DATE_Y,0)) side=21;
        else if(drawer==1 && (u32)x-DATE_X<720-DATE_X && (u32)y-168<144) side=y<DATE_Y?22:23;
        if(id==0x400D0) {
            if(side) {hud_down=side;return 1;}
            if(drawer) {drawer=dial_selected=0;hud_down=CONSUMED;return 1;}
            hud_down=0;press_x=x;press_y=y;
            u32 hit=field(x,y);
            if(hit!=WB || dial_selected!=WB)dial_selected=0;
            hud_down=EV_DRAG && hit==EV?ev_begin():hit;
            return hud_down!=0;
        }
        /* A small slip off a tab must not activate a different control. */
#if LUT_TNCS == 59
        if(!side && down>=QUICK_TAB && ((!x && !y) || (x==-1 && y==-1) ||
           (down==QUICK_TAB && tab_hit(x,y,drawer==3?QUICK_X:720,QUICK_Y,RELEASE_PAD)))) side=down;
#endif
        if(!side && (down==21 || down==24) &&
           ((!x && !y) || (x==-1 && y==-1) ||
            tab_hit(x,y,down==24?edge:date_edge,down==24?FILTER_Y:DATE_Y,RELEASE_PAD)))
            side=down;
        if(down==side) {
            if(side==21 || side==24) {
                if(side==24 && drawer!=2) {
                    if(!strip_ok()) return 1;
                    panel_slot=grade_slot(MARK);
                    if(panel_slot==BW_SLOT)return 1;
                    control=panel_slot<=SD_SLOTS?4:3;
                }
                u32 d=side==21?1:2;drawer=drawer==d?0:d;
                dial_selected=drawer==2?GRADE_DIAL:0;
#if LUT_TNCS == 59
            } else if(side==QUICK_TAB) {
                drawer=drawer==3?0:3;
                dial_selected=0;
            } else if(side>=QUICK_FIRST && side<QUICK_FIRST+3) {
                quick_row=side-QUICK_FIRST;
                dial_selected=QUICK_DIAL;
                revision++;
#endif
            } else if(side>=25) popup_tap(side);
            else if(!ROLL() && !MEM32(0xc14098a0u) && !MEM32(0xc1513908u)) {
                /* v149 label handler: LIVE=0, DATE=1; queues its own save. */
                if(((u32 (*)(u32))0x15e0cb1u)(side==22)) revision++;
            }
        }
        return 1;
    }
    if (dial_selected && id==0x200C1) {
        if (!hud_visible() || (dial_selected!=QUICK_DIAL && !strip_ok())) {dial_selected=0;return 0;}
        u32 data=msg[3] && !(msg[3]&3)?MEM32(msg[3]+4):0;
        if (data && !(data&3)) {
            u32 delta=MEM32(data);
            if (delta==1 || delta==~0u) {
                u32 f=dial_selected;
                if(f==1) APPLY_INDEX(lut_next(delta==1?1:2));
#if LUT_TNCS == 59
                else if(f==ASSIST) {if(assist_on!=(delta==~0u)) assist_toggle();}
                else if(f==QUICK_DIAL && drawer==3) quick_step(delta);
#endif
                else if(f==GRADE_DIAL && drawer==2) adjust_mix(-(int)delta);
                else if(f==WB) wb_step(delta);
                else if(f==EV) ev_step(delta);
                else if(f==11) focus_step(delta);
                else if(f>=6 && f<=10) photo_step(f,delta);
                else if(f==5) {
                    u32 iso=get_prop(5)-delta;
                    if(iso<=9 && can_change(5,iso)) SELECT(5,iso,0);
                } else if(f==2 || f==3) {
                    ((void (*)(u32))0x12cc94u)(0xc14249a0u-(f-2)*192);
                    ((void (*)(const u32 *))0x12fb30u)(msg);
                }
            }
        }
        return 1;
    }
    return 0;
}

static void number(int x,u32 v,int end,int auto_iso) {
    char s[12];char *p=s+11;*p=0;
    do { *--p='0'+v%10;v/=10; } while(v);
    if(auto_iso) *--p='A';
    hud_center(x,BOTTOM_TEXT,p,end,0);
}
static void ev_track(volatile u8 *p,int i) {
    int step=i-15,n=step<0?-step:step,x=310+3*i;
    char value[]={step<0?'-':'+','0'+n/3,'.',"037"[n%3],0};
    rect(p,302,428,106,48,0x16);
    hud_center(302,429,step?value:"0.0",408,0);
    rect(p,310,464,91,2,0xc6);
    for(int j=310;j<=400;j+=9) rect(p,j,461,1,8,0xc6);
    rect(p,354,458,3,14,0xdb);
    if(n) rect(p,step<0?x:355,463,n*3,4,0xe3);
    rect(p,x-3,457,7,16,0xe3);
}
static void ev_readout(volatile u8 *p,u32 meter,int enabled,int selected) {
    int i=meter>=EV_COMPENSATION?ev_index():(int)meter-1;
    if((u32)i>30) {hud_center(300,BOTTOM_TEXT,"--",410,0);return;}
    if(EV_DRAG && meter==EV_SLIDING) {ev_track(p,i);return;}
    if(EV_DRAG && enabled && !selected) {
        /* Leave the preview and aspect mask visible inside the touch frame. */
        for(int k=0;k<2;k++) {
            u8 ink=k?0xc6:0x16;
            rect(p,300+k,426+k,110-2*k,1,ink);rect(p,300+k,477-k,110-2*k,1,ink);
            rect(p,300+k,426+k,1,52-2*k,ink);rect(p,409-k,426+k,1,52-2*k,ink);
        }
    }
    if(i==15) {
        if(EV_DRAG && enabled) {
            rect(p,309,435,93,3,0x16);rect(p,310,436,91,1,0xc6);
            rect(p,351,430,9,12,0x16);rect(p,352,431,7,10,0xdb);
        }
        rect(p,331,445,28,28,0x16);
        rect(p,333,447,24,24,0xdb);
        for(int j=0;j<22;j++)rect(p,334,448+j,22-j,1,0x16);
        rect(p,336,454,10,2,0xdb);rect(p,340,450,2,10,0xdb);
        rect(p,344,463,10,2,0x16);
        bottom_text(365,"0",410);
        return;
    }
    /* Mirror the zero post and the thirds. Three bars per dot (1 EV). */
    int neg=i<15,zero=neg?400:310,step=neg?-6:6,n=neg?15-i:i-15;
    hud_text(zero-5,426,"0",410,1);
    hud_text(neg?304:382,426,neg?"-5":"+5",410,1);
    for(int j=1;j<=5;j++) {
        int x=zero+j*3*step;
        rect(p,x-3,449,7,7,0x16);rect(p,x-2,450,5,5,0xdb);
    }
    for(int j=0;j<=n;j++) {
        int x=zero+j*step,y=j?456:449;
        rect(p,x-3,y,6,474-y,0x16);rect(p,x-2,y+1,4,472-y,0xdb);
    }
}
static void iso_icon(volatile u8 *p) {
    static const u8 iso[]={31,4,4,4,4,4,31, 15,16,16,14,1,1,30, 14,17,17,17,17,17,14};
    rect(p,446,430,44,15,0x16);rect(p,447,431,42,13,0xdb);
    for(int c=0;c<3;c++) for(int y=0;y<7;y++) for(int x=0;x<5;x++)
        if(iso[c*7+y]&(16>>x))rect(p,451+c*12+x*2,434+y,2,1,0x16);
}
static void top_text(u32 f,int y,const char *s) {
    hud_center(cells[f].left,y,s,cells[f].right,1);
}
static void highlight(volatile u8 *p,u32 f) {
    const struct cell *c=cells+f;
    int x=c->left+1,w=c->right-c->left-2,y=6,h=48;
    if(c->top==TOUCH_TOP) {x--;w+=2;y=BOTTOM_TEXT-9;h=40;}
    if(f==ISO || f==EV) {y=426;h=52;}
    if(f==RATIO || f==SIZE || f==VIDEO) {y=c->top;h=f==VIDEO?60:30;}
    rect(p,x,y,w,h,0xea);
    rect(p,x+2,y+2,w-4,h-4,f==FILM?0x16:0x18);
}
#include "hud_icons.h"
/* Each 31px glyph has a clear border. Dilate the ink by one pixel for
 * contrast against bright subjects, leaving the rest of the HUD clear. */
static void hud_icon(volatile u8 *p,int cx,int cy,u32 icon) {
    const u8 *rows=hud_icons[icon];
    p+=(cy-15)*720+cx-15;
    u32 prev=0,bits=0;
    for(int y=0;y<31;y++,p+=720) {
        u32 next=hud_rows[rows[y]],mask=prev|bits|next;
        mask|=(mask<<1)|(mask>>1);
        for(int x=0;mask;x++,mask>>=1)
            if(mask&1) p[x]=(bits>>x)&1?0xdb:0x16;
        prev=bits;bits=next;
    }
}
static void bars(volatile u8 *p,u32 state) {
    u32 active=(state>>3)&15,meter_ev=state>>EV_SHIFT;
    /* Packed into the retired film animation by build_lut_page.py. */
    const struct labels {char names[9][12],video[12][7],ratio[4][5],sizes[8][4];} *text=(const struct labels *)0x15fa918u;
    const char (*names)[12]=text->names,(*video)[7]=text->video,(*ratio)[5]=text->ratio,(*sizes)[4]=text->sizes;
    u32 i=lut_index(),mode=MEM32(0xC09C3038u),v=get_prop(0x66),fmt=get_prop(8),iso=get_prop(5);
    if(active==VIDEO && pending_video) v=pending_video-1;
    osd_fill_rows(p,720,60,0x18);
    /* v149 also dirties the area above the text when leaving review. */
    osd_fill_rows(p+400*720,720,80,0x18);
#if LUT_TNCS == 59
    ratio_mask(p);
#endif
    int selected=active && active<sizeof(cells)/sizeof(*cells) && active!=PEAK_HIT && active!=QUICK_DIAL;
    if(selected)highlight(p,active);
    rect(p,7,5,64,50,0xde);
    char letter[]={"APASMPSC"[mode&7],0};
    if(mode) hud_center(7,5,letter,71,2);
    else hud_center(7,17,"AUTO",71,1);
    if(i<9) top_text(FILM,17,names[i]);
    else {
        int x=(cells[FILM].left+cells[FILM].right)/2;
        rect(p,x-48,15,96,30,0xdb);label(p,x-44,20,i-9);
    }
    u32 flash=get_prop(14);
    int cx=(cells[FLASH].left+cells[FLASH].right)/2;
    hud_icon(p,cx,30,ICON_FLASH+(flash<4?flash:1));
#if LUT_TNCS == 59
    hud_icon(p,(cells[ASSIST].left+cells[ASSIST].right)/2,30,ICON_LAMP+(state&1));
#endif
    top_text(VIDEO,2,"MP4");top_text(VIDEO,32,v<12?video[v]:"-");
#if LUT_TNCS == 59
    u32 aspect=ratio_active();
    if(aspect>=4) {
        char name[12];ratio_text(name,aspect);
        extern void ratio_small(volatile u8 *,const char *);
        ratio_small(p,name);
    } else
#endif
    top_text(RATIO,2,ratio[get_prop(3)&3]);
    top_text(SIZE,32,sizes[get_prop(2)&7]);
    top_text(FORMAT,17,fmt==1?"RAW":fmt==2?"R+J":"JPG");
    u32 focus=focus_mode();
    top_text(FOCUS,17,focus==2?"MF":focus==1?"AFC":"AFS");
    top_text(PEAK_HIT,17,"PEAK");
    if(state&128u) {
        rect(p,591,42,44,5,0x16);
        rect(p,592,43,42,3,0xed);
    }
    rect(p,657,16,56,28,0x16);rect(p,652,23,6,14,0x16);
    rect(p,658,17,54,26,0xdb);rect(p,653,24,5,12,0xdb);rect(p,660,19,50,22,0x18);
    u32 bat=MEM32(0xC14010C4u);
    for(u32 j=0;j<4 && j*25<bat;j++) rect(p,698-12*j,22,9,16,bat<=25?0xde:0xdb);
    u32 meter=get_prop(16);
    hud_icon(p,30,459,ICON_METER+(meter<3?meter:1));
    bottom_text(76,"F",94);
    bottom_text(94,MEM8(0xC1424A2Cu)?(char *)0xC1424A2Cu:"-.-",170);
    hud_center(170,BOTTOM_TEXT,MEM8(0xC142496Cu)?(char *)0xC142496Cu:"--",300,0);
    ev_readout(p,meter_ev,mode-1<3 && !ROLL(),active==EV);
    iso_icon(p);
    u32 reading=iso && iso<=9?100u<<(iso-1):HUD_AUTO_ISO;
#if LUT_TNCS == 59
    /* Compare the exact reading we paint, even if AE changes mid-draw. */
    painted_auto_iso=iso?~0u:reading;
#endif
    number(cells[ISO].left,reading,cells[ISO].right,iso==0);
    wb_label();
    u32 left=MEM32(0xC1424AFCu);
    if(MEM8(0xC09B7EEAu) && left<=999999u)
        number(636,left>9999?9999:left,719,0);
    else bottom_text(675,"--",718);
#if LUT_TNCS == 59
    /* Tint only the selected glyphs, preserving outlines and warning marks. */
    if(selected) {
        const struct cell *c=cells+active;
        int y=c->top==TOUCH_TOP?426:c->top;
        int end=c->top==TOUCH_TOP?478:active==RATIO?30:60;
        for(;y<end;y++) {
            volatile u8 *row=p+720*y;
            for(int x=c->left;x<c->right;x++) if(row[x]==0xdb) row[x]=0xe3;
        }
    }
#endif
}

/* Extend the original photo renderer's dirty mask before it locks OSD. */
static u32 hud_state(void) {
    if(!hud_visible()) return 0;
    /* A newly entered M with no measurement must not keep the previous
     * P/A/S compensation number on screen. Snapshot source and value. */
    u32 meter=MEM32(0xc09c3038u)==4?manual_meter:
        EV_DRAG && hud_down==EV && dial_selected==EV?EV_SLIDING:EV_COMPENSATION;
#if LUT_TNCS == 59
    u32 icon=assist_on;
#else
    u32 icon=MEM32(0xC1434550u)&3u;
#endif
    return 4u|icon|(dial_selected<<3)|(sp_on<<7)|(drawer<<8)|((revision&0xffff)<<10)|(meter<<EV_SHIFT);
}
__attribute__((used)) static u32 hud_changed(void) {
    u32 state=hud_state();
    if(!state) {painted=0;return 0;}
#if LUT_TNCS == 59
    /* At a steady shutter and aperture only Auto ISO may have changed. */
    u32 shown=painted_auto_iso;
    if(shown!=~0u && shown!=HUD_AUTO_ISO) return 1;
#endif
    /* Capture review can clear layer 1 without changing the photo snapshot.
       Check the solid corner of the mode badge before skipping the commit. */
    u32 d=drawer;
    return state!=painted || MEM8(0x43218000u+6*720+8)!=0xde ||
        MEM8(0x43218000u+FILTER_Y*720+(d==2?POP_X:720)-3)!=TAB_BG ||
        MEM8(0x43218000u+DATE_Y*720+(d==1?DATE_X:720)-3)!=(d>=2?0x16:TAB_BG)
#if LUT_TNCS == 59
        || (d!=2 && MEM8(0x43218000u+QUICK_Y*720+(d==3?QUICK_X:720)-3)!=TAB_BG)
#endif
        ;
}
/* Repeat (index 3) may return from review with the old layer flag cleared.
   Rejoin v149's normal checks, snapshot, canvas selection and commit. */
__asm__(".text\n.balign 4\n.global hud_gate_v\nhud_gate_v:\n"
        "cmp r0,#1\n bxeq lr\n cmp r6,#3\n bne 1f\n"
        "push {r0-r3,ip,lr}\n bl hud_changed\n cmp r0,#1\n pop {r0-r3,ip,lr}\n bx lr\n"
        "1: cmp r0,#1\n bx lr\n");
__asm__(".text\n.balign 4\n.global hud_dirty_v\nhud_dirty_v:\n"
        "push {r0-r3,ip,lr}\n bl hud_changed\n orr r5,r5,r0\n pop {r0-r3,ip,lr}\n cmp r5,#0\n bx lr\n");
static int live_canvas(void) {
    return MEM32(0xC09D0628u)==720 && MEM32(0xC09D062Cu)==480 &&
        MEM32(0xc14c3218u)==1 && MEM32(0xc14c3210u)==0x43218000u;
}

static void popup_draw(volatile u8 *p,u32 slot) {
    static const u8 ink[]={0xf3,0xdd,0xdc,0x9e,0xea,0xfd,0xff};
    static const char *const colors[]={"红","橙","黄","绿","青","蓝","洋红"};
    static const char *const names[]={"色相","饱和度","明度","整体饱和度","滤镜强度"};
    const signed char *g=pending_mix==slot?draft:grades[slot-1];
    rect(p,POP_X,POP_Y,POP_W,POP_H,0x16);
    hud_label(p,POP_X+16,82,"滤镜调色",POP_X+142);
    hud_label(p,POP_X+194,82,"重置",POP_X+270);
    rect(p,POP_X+276,82,2,26,0x86);
    hud_label(p,POP_X+292,82,"确定",POP_X+342);
    for(int i=0;i<COLORS;i++) {
        int x=POP_X+8+STEP*i;
        if(channel==(u32)i) rect(p,x+1,120,46,44,0xdb);
        rect(p,x+3,122,42,40,0x35);
        rect(p,x+3,153,42,9,ink[i]);
        hud_label(p,x+(i==6?2:13),124,colors[i],x+46);
    }
    for(int i=0;i<5;i++) {
        int y=POP_Y+(i+2)*STEP;
        int v=g[tune_index(i)]*(i==0?1:i==2?2:5)+(i>=3?100:0);
        int n=v<0?-v:v;
        char val[6],*s=val+5;*s=0;
        if(i) *--s='%';
        do {*--s='0'+n%10;n/=10;} while(n);
        if(v<0) *--s='-';else if(v && i<3) *--s='+';
        if(i==3) rect(p,POP_X+12,y-1,328,2,0x86);
        hud_label(p,POP_X+16,y+11,i==4 && slot>SD_SLOTS?"调色强度":names[i],POP_X+136);
        rect(p,POP_X+150,y+22,20,4,0xdb);
        rect(p,POP_X+306,y+22,20,4,0xdb);rect(p,POP_X+314,y+14,4,20,0xdb);
        int center=POP_X+238;
        if(control==(u32)i) {
            rect(p,center-50,y+3,100,42,0xea);rect(p,center-47,y+6,94,36,0x35);
        }
        int half=7*(int)(val+5-s);
        hud_text(center-half-(i?0:4),y+11,s,center+48,1);
        if(!i) {
            rect(p,center-4+half,y+15,7,7,0xdb);
            rect(p,center-2+half,y+17,3,3,control?0x16:0x35);
        }
    }
}
enum { TAB_PLAIN, TAB_PALETTE, TAB_WRENCH };
static void side_tab(volatile u8 *p,int edge,int cy,int icon,int open) {
    int cx=edge-TAB_W/2,top=cy-TAB_H/2;
    /* The long side touches the screen or drawer. Leave both cut corners transparent. */
    rect(p,edge-TAB_W,top+SLOPE,TAB_W,TAB_H-2*SLOPE,TAB_BG);
    for(int i=0;i<SLOPE;i++) {
        int w=(TAB_W*i+TAB_W/2)/SLOPE;
        rect(p,edge-w,top+i,w,1,TAB_BG);
        rect(p,edge-w,top+TAB_H-1-i,w,1,TAB_BG);
    }
    if(icon) {
        const u8 *rows=hud_icons[ICON_TAB+icon-1];
        volatile u8 *dst=p+(cy-26)*720+cx-15;
        for(int y=0;y<29;y++,dst+=720) {
            for(u32 mask=hud_rows[rows[y]];mask;mask&=mask-1)
                dst[31-__builtin_clz(mask&-mask)]=0xdb;
        }
        cy+=17;
    }
    int h=icon?10:12;
    for(int i=-h;i<=h;i++) {
        int dx=h/2-(i<0?-i:i);
        rect(p,cx-3+(open?dx:-dx),cy+i,6,1,0xdb);
    }
}
#if LUT_TNCS == 59
static void quick_draw(volatile u8 *p) {
    static const char *const names[]={"数码变焦","相册样式","屏幕亮度"};
    u32 z=photo_zoom(),b=get_prop(0x80);
    char zoom[]={'1'+z/2,'.',z&1?'5':'0','X',0};
    char light[]={b<3?'-':'+','0'+(b<3?3-b:b-3),0};
    rect(p,QUICK_X,QUICK_TOP,720-QUICK_X,3*QUICK_H,0x16);
    for(u32 i=0;i<3;i++) {
        int y=QUICK_TOP+QUICK_H*i;
        const char *v=i==0?(get_prop(8)||ROLL()?"--":z?zoom:"0"):i==1?(album_native?"放大":"滚动"):b>6?"--":b==3?"0":light;
        if(i)rect(p,QUICK_X+12,y,216,1,0x57);
        hud_label(p,QUICK_X+14,y+23,names[i],QUICK_X+132);
        int selected=dial_selected==QUICK_DIAL && quick_row==i;
        if(selected)rect(p,612,y+11,96,50,0xea);
        rect(p,615,y+14,90,44,0x35);
        if(i==1)hud_label(p,638,y+23,v,705);
        else hud_center(615,y+23,v,705,1);
        if(selected) for(int j=y+14;j<y+58;j++) for(int x=615;x<705;x++)
            if(p[j*720+x]==0xdb)p[j*720+x]=0xe3;
    }
}
#endif
static void side_panel(volatile u8 *p) {
    static u32 last_drawer;
    u32 active=drawer;
    if(active==2 && !panel_slot) active=0;
    int edge=active==2?POP_X:720;
    if(last_drawer==2 && active!=2) {
        rect(p,POP_X,POP_Y,POP_W,POP_H,0x18);
        rect(p,POP_X-TAB_W,FILTER_Y-TAB_H/2,TAB_W,TAB_H,0x18);
    }
    if(last_drawer==3 && active!=3) {
        rect(p,QUICK_X,QUICK_TOP,720-QUICK_X,3*QUICK_H,0x18);
        rect(p,QUICK_X-TAB_W,QUICK_Y-TAB_H/2,TAB_W,TAB_H,0x18);
    }
    if(last_drawer==1 && active!=1) {
        rect(p,DATE_X,168,720-DATE_X,144,0x18);
        rect(p,DATE_X-TAB_W,DATE_Y-TAB_H/2,TAB_W,TAB_H,0x18);
    }
    last_drawer=active;
    side_tab(p,edge,FILTER_Y,TAB_PALETTE,active==2);
    if(active==2) {popup_draw(p,panel_slot);return;}
#if LUT_TNCS == 59
    side_tab(p,active==3?QUICK_X:720,QUICK_Y,TAB_WRENCH,active==3);
    if(active==3) {quick_draw(p);return;}
#endif
    side_tab(p,active==1?DATE_X:720,DATE_Y,TAB_PLAIN,active==1);
    if(!active) return;
    for(int i=0;i<2;i++) {
        int y=168+72*i;
        int enabled=!HDR && !ROLL() && (i || MEM8(0xc1401190u)!=1);
        int on=i?SWITCH!=LOFF:DATE_WORD==DATE_ON;
        rect(p,DATE_X,y,720-DATE_X,72,0x16);
        hud_text(i?653:649,y+5,i?"LIVE":"DATE",718,1);
        rect(p,652,y+38,48,24,!enabled?0x86:on?0x9e:0x57);
        if(enabled) rect(p,on?678:654,y+40,20,20,0xdb);
    }
}

static void paint_photo(u32 state) {
    volatile u8 *p=(volatile u8 *)0x43218000u;
    bars(p,state);
    side_panel(p);
#if LUT_TNCS != 59
    static const u8 colors[]={0x86,0xDC,0xED,0x86};
    u8 ink=colors[state&3];
    for (int r=0;r<4;r++) {
        int width=11-r*3;
        for (int i=-width;i<=width;i++) {
            volatile u8 *q=p+(20+6*r+(i*i>>5))*720+291+i;
            for (int k=0;k<3;k++,q+=720)
                *q=ink;
        }
    }
#endif
    painted=state;
}
void lut_hud(void) {
    u32 state=hud_state();
    if(!state || !live_canvas() || !(MEM32(0xc1417dc8u)&1)) {painted=0;return;}
    paint_photo(state);
}


#pragma clang attribute pop
