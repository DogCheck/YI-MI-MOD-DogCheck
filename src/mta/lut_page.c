/* M1 3.2+ v149. Page 4003, paged LUTs. Only the SD module is changed.
 * The baked-in profile has B matrix + gamma (in MAIN on ISP v1). The optional
 * SD bank contains compact, pointer-free A profiles and name bitmaps. */
#include "../module/mod.h"
#include "mta_dev.h"
#include "soft_peak.h"
#include "lut_profile.h"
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
volatile u32 dial_selected,drawer;
static volatile u32 hud_down, painted;
/* One-based edit slots: 1..26 SD, M9, Standard, then v149 in ISP order. */
enum { SD_SLOTS=26, M9_SLOT=SD_SLOTS+1, STD_SLOT=M9_SLOT+1, GRADE_SLOTS=STD_SLOT+8 };
static Grade grades[GRADE_SLOTS],draft;
static u8 edited[GRADE_SLOTS];
static u32 channel,control,panel_slot;
static volatile u32 grade_rev;
static volatile u32 pending_mix,mix_time,pending_video;
extern void open_peak_settings(void);
volatile u32 lut_live,lut_aux;
extern void converter(u32,u32), live_apply(u32);
extern u32 slot_now(void);

/* Called from both v149's dial/first page and our paginated grid. Do not
 * change 015f0994 itself: other settings use it for a full refresh. */
void lut_refresh(void) {
#ifdef LUT_ISP_V1
    if(isp1_bound()) {isp1_request(0);return;}
#endif
    u32 one=1;
    file_job((void (*)(u32 *))0x015F0994u,&one,4);
}

static void apply_grade(u32 s) {
#ifdef LUT_ISP_V1
    if(isp1_bound()) {isp1_request(1);return;}
#endif
    converter(0x69,s);live_apply(0);
}

static const struct profile *profile(u32 i) {
    return i ? &((const struct bank *)(BANK-VIEW))->slots[i-1] : (const struct profile *)PRIMARY;
}
static u32 custom_slot(u32 key) {
    if (key == 0x314C394Du) return 1;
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
    /* Native records stop at key; they have no SD label or inline matrix. */
    return (const struct profile *)(NATIVE_REC+(n-STD_SLOT-1)*112);
}
static u32 grade_slot(u32 key) {
    u32 n=custom_slot(key);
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
        if(file_read(f,(void *)(BANK+off),len) || f[3]!=len) break;
        off+=len;
    }
    file_close(f);
    error=2;
    if (!off || off!=n) goto fail;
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
#ifdef LUT_ISP_V1
    /* The saved SD key can resolve to Standard before the card loads. Let
     * the worker wait for the photo page, even if live view is still off. */
    if(isp1_bound()) {isp1_request(1);return;}
#endif
    if (PAGE_NOW==PHOTO_PAGE && !MOVIE && MEM8(0xC14C76D2u)==1 && !ROLL()) {
        u32 s=slot_now();
        if (s<=4 && MEM32(VIEW+0x41464u)==(0xEA000000u|((0x15DA604u-0x4146Cu)>>2))) {
            apply_grade(s);
        }
    }
    return;
fail:
    dev_log_begin("LUT_ERR");dev_log_u32(error);dev_log_end(0);
}
u32 lut_selected(void) { return chosen(); }
u32 lut_entries(void) { return loaded+1; }
u32 lut_sheet(void) { return second+1; }

/* The author's setter stores one private word beside Standard. No custom
 * value is ever written into an official property or used as a UI index. */
u32 lut_set(u32 v) {
    u32 i=v-14u;
    if (i<=loaded) { MARK=profile(i)->key; return 0; }
    return ((u32 (*)(u32))0x015E1010u)(v);
}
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
__attribute__((used)) static u32 lut_resolve(void) {
    static u32 last_slot,last_rev;
    u32 n=grade_slot(MARK),custom=n<=M9_SLOT;
    const struct profile *p=grade_base(n);
#ifdef LUT_ISP_V1
    if(isp1_prepare(p,grades[n-1],&grade_rev,n<=SD_SLOTS)) return custom;
#endif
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
}
/* ISP setup depends on scratch values below its stack. Only use registers
 * in all three bridges. Hook the author's existing record readers. */
__asm__(
    ".text\n.balign 4\n.global lut_mode_v\nlut_mode_v:\n"
    "push {r0-r3,ip,lr}\n bl lut_resolve\n cmp r0,#0\n pop {r0-r3,ip,lr}\n"
    "movne r5,#0x28\n bne lm_done\n mov r0,#7\n b lm_next\n"
    ".global lut_eq_v\nlut_eq_v:\n"
#ifdef LUT_ISP_V1
    "ldr ip,=isp1_active\n ldr ip,[ip]\n cmp ip,#0\n bne isp1_eq\n"
#endif
    "ldr ip,=lut_live\n ldr ip,[ip]\n cmp ip,#0\n beq 1f\n"
    "ldr r0,[ip,#104]\n cmp r0,r8\n bne 1f\n cmp r8,#0x28\n beq le_use\n"
    /* Scene slots and film rolls bypass lut_resolve; ignore stale edits there. */
    "ldr r0,=0xc09c3038\n ldr r0,[r0]\n cmp r0,#4\n bhi 1f\n"
    "ldr r0,=0xc1411090\n ldrb r0,[r0,#3]\n cmp r0,#0x52\n beq 1f\n"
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
    ".global lut_mat_v\nlut_mat_v:\n ldr r0,[r2,#0x44]\n cmp r0,#0x28\n bne lb_old\n"
#ifdef LUT_ISP_V1
    "ldr r3,=isp1_active\n ldr r3,[r3]\n cmp r3,#0\n beq 5f\n"
    "ldr r3,[r3]\n ldr ip,[r3,#104]\n cmp ip,#0x28\n beq lb_use\n b lb_old\n 5:\n"
#endif
    "ldr r3,=lut_aux\n ldr r3,[r3]\n cmp r3,#0\n beq lb_old\n b lb_use\n"
    ".global lut_gamma_v\nlut_gamma_v:\n ldr r0,[r5,#0x44]\n cmp r0,#0x28\n bne lg_old\n"
#ifdef LUT_ISP_V1
    /* MAIN v1 uses one immutable M9 table for both highlight selectors. */
    "ldr r0,=isp1_active\n ldr r0,[r0]\n cmp r0,#0\n beq 6f\n"
    "ldr r0,[r0]\n ldr ip,=0x164d1b0\n cmp r0,ip\n bne 6f\n"
    "ldr r0,[r5,#16]\n cmp r0,#5\n ldrne r0,=0xc0927000\n bxne lr\n 6:\n"
#endif
    "ldr r0,=lut_aux\n ldr r0,[r0]\n cmp r0,#0\n ldrne r0,[r0,#100]\n b lg_use\n"
    ".ltorg\n"
);

static void ev_tick(void);
static void action_tick(void);
__attribute__((noinline)) void lut_tick(void) {
    ev_tick();
    if(pending_mix || pending_video) action_tick();
#ifdef LUT_ISP_V1
    isp1_tick();
#endif
    if (PAGE_NOW!=PHOTO_PAGE || MOVIE || (drawer==2 && panel_slot!=grade_slot(MARK))) {
        dial_selected=hud_down=painted=drawer=0;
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
        if(second>=1+loaded/9) return 1;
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
    if(second) i+=(second-1)*9;
    if ((second && (i>loaded || active==i+1)) || DIAL()>4 ||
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
    for(u32 k=0;k<88*20;++k) {
        u32 v=i?((data[k/8]>>(k&7))&1)*3:((data[k/4]>>((k&3)*2))&3);
        u32 row=k/88, col=k%88;
        if (!v) continue;
        fb[(y+row)*720+x+col]=ink[v];
    }
}
/* JPEG save task and v149's playback file worker, never the screen task. */
#define INDEX_FILE "\\M1LUT.IDX"
static volatile u32 shot_key,pb_slot;
static volatile u32 pending[4][2],head,tail;
static int retry_bank(void) {return !loaded && attempts && attempts<3;}
int lut_pending(void) {return head!=tail || retry_bank();}
void lut_flush(void) {
    if(head==tail && retry_bank() && !MOVIE) lut_load_bank();
    u32 t=tail,n=head-t;
    if(n>4-(t&3)) n=4-(t&3);
    if(n && dev_sd_append_log(INDEX_FILE,(const void *)pending[t&3],8*n)>0) tail=t+n;
}
static u32 photo_id(const volatile u8 *name) {
    u32 hash=5381;
    for(int i=0;i<8;i++) hash=hash*33+MEM8(0xc14038d4u+i);
    for(int i=0;i<8;i++) hash=hash*33+name[i];
    return hash;
}
void lut_closed(u32 ok,u32 jpg) {
    ((void (*)(u32,u32))0x15e6f35u)(ok,jpg);
    u32 h=head;
    if(ok && jpg && shot_key && h-tail<4) {
        pending[h&3][0]=photo_id((const volatile u8 *)0xc14093f0u);
        pending[h&3][1]=shot_key;
        head=h+1;
    }
}
extern s32 file_seek(u32 *,u32,u32 *);
__attribute__((used)) static u32 lut_read(u32 mode,const u8 *path) {
    if(mode!=40) return ((u32 (*)(u32))0x15e0e70u)(mode);
    u32 id=photo_id(path+15),f[4]={0},buf[32],res[2],key=0;
    pb_slot=99;
    u32 t=tail;
    for(u32 h=head;h!=t && !key;) {
        u32 i=--h&3;
        if(pending[i][0]==id) key=pending[i][1];
    }
    if(!key && !file_open(f,INDEX_FILE,0)) {
        u32 end=file_size(f);
        while(end && end<=131072 && !(end&7) && !key) {
            u32 len=end>sizeof(buf)?sizeof(buf):end;
            end-=len;f[1]=end;f[2]=0;
            if(file_seek(f,0,res) || file_read(f,buf,len) || f[3]!=len) break;
            for(int i=len/4-2;i>=0;i-=2) if(buf[i]==id) {key=buf[i+1];break;}
        }
        file_close(f);
    }
    for(u32 j=0;j<=loaded;j++) if(key && profile(j)->key==key) pb_slot=j;
    return 9;
}
__asm__(".text\n.balign 4\n.global lut_read_v\nlut_read_v:\n mov r1,r6\n b lut_read\n");
u32 playback_lut_label(void) {
    u32 n=((u32 (*)(void))0x15f0680u)();
    if(n!=9) return n;
    volatile u8 *p=(volatile u8 *)FRAME;
    if((u32)p>=0x431b3800u && (u32)p<=0x43345800u && !(((u32)p-0x431b3800u)%0x64800u)) {
        rect(p,56,356,110,30,0xdb);rect(p,56,356,10,30,0xde);
        label(p,71,361,pb_slot);
    }
    return 9;
}
/* v149 keeps the date origin in r6. Skip its native label only for custom LUTs. */
__asm__(".text\n.balign 4\n.global playback_label_v\nplayback_label_v:\n"
        "push {ip,lr}\n bl playback_lut_label\n pop {ip,lr}\n"
        "cmp r0,#9\n moveq r6,#182\n moveq r0,#0\n bx lr\n");
static void indicator(volatile u8 *p) {
    rect(p,315,186,16,108,0x16);
    u32 pages=2+loaded/9;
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
    if(index>loaded) return;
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
    u32 last=strip_ok()?9+loaded:8;
    return dir==1 ? (i>=last ? 0:i+1) : (i ? i-1:last);
}
u32 lut_next(u32 dir) { return advance(lut_index(),dir); }

static int photo_ready(void) {
    return PAGE_NOW==PHOTO_PAGE && !MOVIE && MEM8(0xC14C76D2u) &&
        MEM8(0xC1513614u) && !MEM32(0xC1424B10u) &&
        !MEM32(0xC15147B4u) && !MEM32(0xC15147B8u) && !MEM8(0xC1514787u) &&
        MEM32(0xC15147C0u)!=2 && !MEM8(0xC14C8DCCu) && MEM8(0xC09B7EE8u) &&
        !MEM32(0xC151475Cu);
}

static int hud_visible(void);
int lut_live_view(void) {
    /* The committed photo HUD is authoritative. Zoom uses its own plane. */
    if((painted&128) && !MEM32(0xc1514764u)) return hud_visible()?2:0;
    return photo_ready() && (s32)MEM32(0xC1513908u)<=0 &&
        (MEM32(0x416D6C2Cu)==1 || MEM32(0xC09C306Cu)==1);
}

/* The last canvas selected by v149 may still be the menu canvas. */
static int hud_visible(void) {
    /* Use the photo page's display state, not the sensor/peaking readiness. */
    return PAGE_NOW==PHOTO_PAGE && !MOVIE && !MEM32(0xC151475Cu) &&
        !MEM32(0xC1424B10u) && !MEM32(0xC1514764u) && !MEM32(0xC15147B4u) &&
        !MEM32(0xC15147B8u) && !MEM8(0xC1514787u) && MEM32(0xC15147C0u)!=2 &&
        MEM32(0xC09C306Cu)==1;
}

/* Leave the camera's aspect-specific source and destination intact. */
void hud_window(u16 *p) {
    if(PAGE_NOW!=PHOTO_PAGE || MOVIE) ((void (*)(u16 *))0x15faef4u)(p);
}
void hud_zoom_window(u16 *p) {
    if(PAGE_NOW!=PHOTO_PAGE || MOVIE) ((void (*)(u16 *))0x15faf70u)(p);
}
static const u16 boxes[]={60,190,325,460,625};
enum { BOTTOM_TEXT=447, BOX_TOP=BOTTOM_TEXT-9, BOX_HEIGHT=40, TOUCH_TOP=416 };
static u32 field(int x,int y) {
    if((u32)y<58 && (u32)x-520<54) return 11;
    if((u32)y<58 && (u32)x-226<42) return 9;
    if((u32)y<58 && (u32)x-316<82) return 10;
    if((u32)y<60 && (u32)x-398<122) return x>=458?8:y<30?6:7;
    if((u32)y-TOUCH_TOP<480-TOUCH_TOP) for(u32 i=0;i<4;i++)
        if(x>=boxes[i] && x<boxes[i+1]) return i+2;
    return 0;
}

extern u32 get_prop(u32);
extern void hud_text(int,int,const char *,int,int);
extern void hud_label(volatile u8 *,int,int,const char *,int);
static void bottom_text(int x,const char *s,int end) {
    hud_text(x,BOTTOM_TEXT,s,end,0);
}
static volatile u32 pending_until,revision;
static u32 ev_last,ev_live,ev_mode,ev_dirty;
static int ev_index(void) {
    u32 value=get_prop(0x12);
    for(int i=0;i<31;i++) if(MEM32(0x619d54u+4*i)==value) return i;
    return -1;
}
static void ev_tick(void) {
    if(!ev_mode) return;
    if(ev_mode!=MEM32(0xc09c3038u) || MOVIE) {ev_mode=0;return;}
    u32 now=now_ms();
    if(PAGE_NOW!=PHOTO_PAGE || now-ev_last>=400) {
        ev_mode=0;
        ((void (*)(u32))0x15ca80u)(0x12);
    } else if(ev_dirty && now-ev_live>=100) {
        ev_live=now;ev_dirty=0;
        ((void (*)(u32))0x15a5b0u)(0x12);
    }
}
static void ev_step(u32 delta) {
    u32 mode=MEM32(0xc09c3038u);
    if(mode-1>=3 || MEM32(0xc14098a0u)) return;
    int i=ev_index();
    if(i<0) return;
    i+=delta==1?-1:1;
    if((u32)i>=31) return;
    u32 value=MEM32(0x619d54u+4*i);
    ((void (*)(u32,u32))0x15a7e0u)(0x12,value);
    if(get_prop(0x12)!=value) return;
    MEM32(0xc09b7ef4u)=i;
    ev_last=now_ms();
    if(ev_mode!=mode) ev_live=ev_last-100;
    ev_mode=mode;ev_dirty=1;revision++;
    ev_tick();
}
static void ev_text(void) {
    int i=ev_index();
    if(i<0) {bottom_text(376,"--",455);return;}
    int n=i<15?15-i:i-15;
    char s[]={i<15?'-':'+','0'+n/3,'.',"037"[n%3],0};
    bottom_text(376,n?s:s+1,455);
}
static int can_change(u32 prop,u32 value) {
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
static u32 focus_mode(void) {return get_prop(11)==1?2:get_prop(9);}
static void focus_step(u32 delta) {
    u32 mode=focus_mode();
    if(mode>2 || !MEM32(0xc15147b0u)) return;
    for(int j=0;j<2;j++) {
        mode=(mode+(delta==1?1:2))%3;
        u32 prop=mode==2?11:9,value=mode==2?1:mode;
        if(can_change(prop,value)) {apply_setting(prop,value);return;}
    }
}
static void photo_step(u32 f,u32 delta) {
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
_Static_assert(FILTER_Y+HIT_H/2<=168 && FILTER_Y-HIT_H/2>=60, "filter overlaps DATE or HUD");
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
    edited[n-1]=n<=SD_SLOTS ? (any || g[MIX]) : (any && g[MIX]!=-20);
    if(changed) grade_rev++;
    ena_dsp();
    if(!changed) return;
    apply_grade(s);
}
/* Own the entire gesture: v149 interprets even a stationary release as a step. */
int lut_input(const u32 *msg,int x,int y) {
    u32 id=msg[2];
    if(id==0x10030 || id==0x10032) {
        if(id==0x10032) {
            shot_key=chosen()?MARK:0;
#ifdef LUT_ISP_V1
            isp1_press(sp_source);
#endif
        }
        if(sp_on) revision++;
        dev_log_begin(id==0x10030?"HALF":"SHOT");
        dev_log_u32(sp_frames);
        dev_log_str(" on=");dev_log_u32(sp_on);
        dev_log_str(" state=");dev_log_u32(sp_state);dev_log_end(0);
    }
    if(id==0x3a) {pending_until=0;revision++;}
    if (id==0x200C0 || (id>>8)==0x100) {
        pending_mix=0;
        if(id==0x200C0 || id==0x10032) pending_video=0;
        dial_selected=hud_down=drawer=0;
        return 0;
    }
    if (id!=0x200C1 && id-0x400D0u>15u) return 0;
    int film=(u32)x-76<150 && (u32)y<58;
    int peak=(u32)x-574<72 && (u32)y<58;
    /* A modal panel owns the whole right edge, including the hidden DATE handle. */
    int edge=drawer==2?POP_X:720,date_edge=drawer==1?DATE_X:720;
    u32 side=0;
    if(tab_hit(x,y,edge,FILTER_Y,0)) side=24;
    else if(drawer==2) side=popup_hit(x,y);
    else if(tab_hit(x,y,date_edge,DATE_Y,0)) side=21;
    else if(drawer==1 && (u32)x-DATE_X<720-DATE_X && (u32)y-168<144) side=y<DATE_Y?22:23;
    if (id==0x400D0) {
        if(side && hud_visible()) {hud_down=side;return 1;}
        if(drawer) {drawer=dial_selected=0;hud_down=3;return 1;}
        u32 target=field(x,y);
        dial_selected=0;
        hud_down=(film && hud_visible() && strip_ok())?1:0;
        if(peak && hud_visible()) hud_down=4;
        if(target && hud_visible())
            hud_down=8+target;
        return hud_down!=0;
    }
    if (id==0x400D1) {
        u32 down=hud_down;
        hud_down=0;
        if(down>=21) {
            /* Accept a missing release point or a small slip into empty space.
             * A swipe cancels hud_down; never retarget another control. */
            if(!side && (down==21 || down==24) &&
               ((!x && !y) || (x==-1 && y==-1) ||
                tab_hit(x,y,down==24?edge:date_edge,down==24?FILTER_Y:DATE_Y,RELEASE_PAD)))
                side=down;
            if(down==side && hud_visible()) {
                if(side==21 || side==24) {
                    if(side==24 && drawer!=2) {
                        if(!strip_ok()) return 1;
                        panel_slot=grade_slot(MARK);
                        control=panel_slot<=SD_SLOTS?4:3;
                    }
                    u32 d=side==21?1:2;drawer=drawer==d?0:d;
                    dial_selected=drawer==2?GRADE_DIAL:0;
                }
                else if(side>=25) popup_tap(side);
                else if(!ROLL() && !MEM32(0xc14098a0u) && !MEM32(0xc1513908u)) {
                    /* v149 label handler: LIVE=0, DATE=1; queues its own save. */
                    if(((u32 (*)(u32))0x15e0cb1u)(side==22)) revision++;
                }
            }
            return 1;
        }
        if(down==1) {
            if((film || (!x && !y)) && hud_visible() && strip_ok()) dial_selected=1;
            return 1;
        }
        if(down>=8 && hud_visible()) {
            u32 f=down-8,mode=MEM32(0xC09C3038u);
            /* Mode masks, low nibble first: F=A/M, S=S/M, EV=P/A/S, ISO=P/A/S/M. */
            if(f && ((!x && !y) || field(x,y)==f) && (f>=6 || (mode-1<4 &&
                ((0x0fu & (0xF7CAu>>((f-2)*4))) & (1u<<(mode-1)))))) {
                dial_selected=f;
            }
            return 1;
        }
        if(down==4 && peak && hud_visible() && sp_ready) open_peak_settings();
        return down!=0;
    }
    if (hud_down && id>=0x400D2) {
        if (id!=0x400D3) hud_down=3;
        return 1;
    }
    if (dial_selected && id==0x200C1) {
        if (!hud_visible() || !strip_ok()) {dial_selected=0;return 0;}
        u32 data=msg[3] && !(msg[3]&3)?MEM32(msg[3]+4):0;
        if (data && !(data&3)) {
            u32 delta=MEM32(data);
            if (delta==1 || delta==~0u) {
                u32 f=dial_selected;
                if(f==1) APPLY_INDEX(lut_next(delta==1?1:2));
                else if(f==GRADE_DIAL && drawer==2) adjust_mix(-(int)delta);
                else if(f==4) ev_step(delta);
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
    bottom_text(x,p,end);
}
static void bars(volatile u8 *p,u32 active) {
    /* Packed into the retired film animation by build_lut_page.py. */
    const struct labels {char names[9][12],video[12][7],ratio[4][5],sizes[8][4];} *text=(const struct labels *)0x15fa918u;
    const char (*names)[12]=text->names,(*video)[7]=text->video,(*ratio)[5]=text->ratio,(*sizes)[4]=text->sizes;
    u32 i=lut_index(),mode=MEM32(0xC09C3038u),v=get_prop(0x66),fmt=get_prop(8),iso=get_prop(5);
    osd_fill_rows(p,720,60,0x18);
    /* v149 also dirties the area above the text when leaving review. */
    osd_fill_rows(p+400*720,720,80,0x18);
    if(active>=2 && active<=5) {
        u32 a=boxes[active-2],w=boxes[active-1]-a;
        rect(p,a,BOX_TOP,w,BOX_HEIGHT,0xea);
        rect(p,a+3,BOX_TOP+3,w-6,BOX_HEIGHT-6,0x18);
    }
    rect(p,7,5,64,50,0xde);
    char letter[]={"APASMPSC"[mode&7],0};
    if(mode) hud_text(25,5,letter,70,2);
    else hud_text(9,17,"AUTO",71,1);
    if(active==1) rect(p,76,6,150,48,0xea);
    if(active==1) rect(p,79,9,144,42,0x16);
    if(i<9) hud_text(88,17,names[i],222,1);
    else {rect(p,103,15,96,30,0xdb);label(p,107,20,i-9);}
    u32 flash=get_prop(14);
    if(active==9) rect(p,224,5,43,47,0xea);
    rect(p,226,8,39,41,0x16);
    for(int j=0;j<15;j++) {
        rect(p,247-j,13+j,8,1,0xdb);
        rect(p,249-j,28+j,8,1,0xdb);
    }
    rect(p,233,27,24,3,0xdb);
    if(!flash || flash==3) hud_text(249,25,flash?"S":"A",265,1);
    if(flash==2) for(int j=0;j<32;j++) rect(p,228+j,12+j,3,2,0xde);
    if(active==10) {
        rect(p,308,0,90,60,0xea);rect(p,310,2,86,56,0x18);
        if(pending_video) v=pending_video-1;
    }
    hud_text(328,3,"MP4",396,1);hud_text(311,28,v<12?video[v]:"-",398,1);
    if(active>=6 && active<=8) {
        u32 x=active==8?458:398,y=active==7?30:0,h=active==8?60:30;
        rect(p,x,y,61,h,0xea);rect(p,x+2,y+2,57,h-4,0x18);
    }
    hud_text(405,2,ratio[get_prop(3)&3],457,1);
    hud_text(405,32,sizes[get_prop(2)&7],457,1);
    hud_text(464,17,fmt==1?"RAW":fmt==2?"R+J":"JPG",518,1);
    if(active==11) {rect(p,520,6,53,48,0xea);rect(p,522,8,49,44,0x18);}
    u32 focus=focus_mode();
    hud_text(524,17,focus==2?"MF":focus==1?"AFC":"AFS",573,1);
    rect(p,574,9,71,42,sp_on?0xed:0x86);rect(p,576,11,67,38,0x16);
    hud_text(581,17,"PEAK",643,1);
    rect(p,652,16,56,28,0x16);rect(p,707,23,6,14,0x16);
    rect(p,653,17,54,26,0xdb);rect(p,707,24,5,12,0xdb);rect(p,655,19,50,22,0x18);
    u32 bat=MEM32(0xC14010C4u);
    for(u32 j=0;j<4 && j*25<bat;j++) rect(p,658+12*j,22,9,16,bat<=25?0xde:0xdb);
    u32 meter=get_prop(16);
    bottom_text(13,meter==0?"[.]":meter==1?"( )":"(O)",66);
    bottom_text(82,"F",100);
    bottom_text(100,MEM8(0xC1424A2Cu)?(char *)0xC1424A2Cu:"-.-",195);
    bottom_text(205,MEM8(0xC142496Cu)?(char *)0xC142496Cu:"--",328);
    bottom_text(332,"EV",374);
    ev_text();
    bottom_text(467,"ISO",520);
    number(iso?522:517,iso && iso<=9?100u<<(iso-1):MEM32(0xC150F9F0u),621,iso==0);
    u32 left=MEM32(0xC1424AFCu);
    if(MEM8(0xC09B7EEAu) && left<=999999u)
        number(708-16*(1+(left>=10)+(left>=100)+(left>=1000)),left>9999?9999:left,719,0);
    else bottom_text(675,"--",718);
}

/* Extend the original photo renderer's dirty mask before it locks OSD. */
static u32 hud_state(void) {
    if(!hud_visible()) return 0;
    return 4u|(MEM32(0xC1434550u)&3u)|(dial_selected<<3)|(sp_on<<7)|(drawer<<8)|(revision<<10);
}
__attribute__((used)) static u32 hud_changed(void) {
    u32 state=hud_state();
    if(!state) {painted=0;return 0;}
    /* Capture review can clear layer 1 without changing the photo snapshot.
       Check the solid corner of the mode badge before skipping the commit. */
    u32 d=drawer;
    return state!=painted || MEM8(0x43218000u+6*720+8)!=0xde ||
        MEM8(0x43218000u+FILTER_Y*720+(d==2?POP_X:720)-3)!=TAB_BG ||
        MEM8(0x43218000u+DATE_Y*720+(d==1?DATE_X:720)-3)!=(d==2?0x16:TAB_BG);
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
static void side_tab(volatile u8 *p,int edge,int cy,int palette,int open) {
    int cx=edge-TAB_W/2,top=cy-TAB_H/2;
    /* The long side touches the screen or drawer. Leave both cut corners transparent. */
    rect(p,edge-TAB_W,top+SLOPE,TAB_W,TAB_H-2*SLOPE,TAB_BG);
    for(int i=0;i<SLOPE;i++) {
        int w=(TAB_W*i+TAB_W/2)/SLOPE;
        rect(p,edge-w,top+i,w,1,TAB_BG);
        rect(p,edge-w,top+TAB_H-1-i,w,1,TAB_BG);
    }
    if(palette) {
        int y=cy-12;
        for(int j=-13;j<=13;j++) for(int i=-13;i<=13;i++)
            if(i*i+j*j<=176 && (i+8)*(i+8)+(j-9)*(j-9)>28)
                p[(y+j)*720+cx+i]=0xdb;
        for(int i=-1;i<=1;i++) rect(p,cx+7*i-2,y-(i?4:9),4,4,TAB_BG);
        for(int i=0;i<18;i++) rect(p,cx-7+i,y+10-i,3,3,TAB_BG);
        cy+=17;
    }
    int h=palette?10:12;
    for(int i=-h;i<=h;i++) {
        int dx=h/2-(i<0?-i:i);
        rect(p,cx-3+(open?dx:-dx),cy+i,6,1,0xdb);
    }
}
static void side_panel(volatile u8 *p) {
    static u32 last_drawer;
    u32 active=drawer;
    if(active==2 && !panel_slot) active=0;
    int edge=active==2?POP_X:720;
    if(last_drawer==2 && active!=2) {
        rect(p,POP_X,POP_Y,POP_W,POP_H,0x18);
        rect(p,POP_X-TAB_W,FILTER_Y-TAB_H/2,TAB_W,TAB_H,0x18);
    }
    if(last_drawer==1 && !active) {
        rect(p,DATE_X,168,720-DATE_X,144,0x18);
        rect(p,DATE_X-TAB_W,DATE_Y-TAB_H/2,TAB_W,TAB_H,0x18);
    }
    last_drawer=active;
    side_tab(p,edge,FILTER_Y,1,active==2);
    if(active==2) {popup_draw(p,panel_slot);return;}
    side_tab(p,active==1?DATE_X:720,DATE_Y,0,active==1);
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
    bars(p,(state>>3)&15);
    side_panel(p);
    static const u8 colors[]={0x86,0xDC,0xED,0x86};
    u8 ink=colors[state&3];
    for (int r=0;r<4;r++) {
        int width=11-r*3;
        for (int i=-width;i<=width;i++) {
            volatile u8 *q=p+(22+6*r+(i*i>>5))*720+292+i;
            for (int k=0;k<3;k++,q+=720)
                *q=ink;
        }
    }
    painted=state;
}
void lut_hud(void) {
    u32 state=hud_state();
    if(!state || !live_canvas() || !(MEM32(0xc1417dc8u)&1)) {painted=0;return;}
    paint_photo(state);
}


#pragma clang attribute pop
