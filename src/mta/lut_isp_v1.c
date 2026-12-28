/* SD-side adapter for 3.2-f3 ISP v1. Linked separately into the two obsolete
 * M9 gamma pages. MAIN already has immutable tables for all ten base looks. */
#include "../module/mod.h"
#include "lut_profile.h"

#define MARK MEM32(0xc1411088u)
#define CURRENT MEM32(0xc140108cu)
#define MONITOR_MODE MEM32(0xc1469728u)
#define GAMMA_SLOT MEM32(0xc1573f88u)
#define ROLL ((u32 (*)(void))0x015e6a75u)
#define NODES ((const struct node *)0x0092477cu)
struct node {u16 h, luma, chroma, hue, index, weight;};
struct layer {
    const struct profile *profile;
    u32 revision;
    u32 planes[144];             /* 6 x 16 followed by 6 x 8, no CEQ control words */
    u32 curve[34];               /* enable, 16 y values, 17 slopes */
};
_Static_assert(sizeof(struct layer)==720, "ISP layer ABI");
static struct layer layers[2];
const struct layer *volatile isp1_active;
static volatile u32 preparing, serial, completed, queued, changed_at;
static u32 retry_token, failures;
static u32 matrix_base;
/* The standalone monitor writer uses the caller's own context. Never run
 * its ordering pass in an unrelated ISP task or during still capture. */
static const u32 *volatile monitor_ctx;
static volatile u32 stage_tone;
volatile u32 isp1_updates;
/* Last CEQ reader per bank, not the requested selection or a job count. */
static volatile struct { const struct profile *profile; u32 revision; } ceq_seen[2];
/* A full-press sample and the following bank-1 CEQ read. No frame or
 * firmware pointers are retained. Word 8 publishes the completed record. */
static volatile u32 pair[16];
extern void converter(u32,u32);
extern u32 slot_now(void);

int isp1_bound(void) {
    /* Stock f3 has the same version string. Also check the actual CEQ and
     * gamma branches, the matrix override and both ends of the node table. */
    return MEM32(0x3e68a4)==0xea14f606u && MEM32(0x3e6da0)==0xea14f4d5u &&
        MEM32(0x3d751c)==0x1b1532b7u && MEM32(0x92477c)==(2337u|(2072u<<16)) &&
        MEM32(0x924898)==(22u|(3788u<<16));
}

static int limit(int x,int lo,int hi) { return x<lo?lo:x>hi?hi:x; }

/* The PC fitter encoded old Standard, NOT (128,128,0) on every node.
 * Ratios are Q12; hue is an unwrapped difference in 1/65536 turns. */
static int response(const u8 *p,int i,int k) {
    int pos=i*3+k,x=p[pos],ref=std_record.rec[pos];
    if(k==2) return 32*((signed char)x-(signed char)ref);
    switch(ref) {
    case 105:return (x*4096+52)/105;
    case 115:return (x*4096+57)/115;
    case 138:return (x*4096+69)/138;
    case 150:return (x*4096+75)/150;
    case 175:return (x*4096+87)/175;
    default:return x*32;
    }
}

static int compose(struct layer *out,const struct profile *p,const signed char *g,int external) {
    /* Q5 sectors at v1 output hues. R,O,Y,G,C,B,M are at 109,139,171,
     * 232,289,351,412 degrees in the Cr/Cb plane. */
    static const u8 sector[24]={176,191,204,220,0,8,18,21,24,33,45,56,67,72,79,88,109,124,133,138,147,151,156,162};
    int strength=20+g[MIX], edit=external?20:strength, prev=0;
    for(int i=0;i<24;i++) {
        const struct node *n=NODES+i;
        if(n->index>=24 || n->weight>4096) return 0;
        int j=n->index,next=j==23?0:j+1;
        int a=sector[i]>>5,b=a==COLORS-1?0:a+1,w=sector[i]&31;
        int value[3],adjust[3];
        for(int k=0;k<3;k++) {
            int x=response(p->rec,j,k),y=response(p->rec,next,k);
            value[k]=x+(((y-x)*n->weight+2048)>>12);
            adjust[k]=(g[3*a+k]*(32-w)+g[3*b+k]*w)*edit/20;
        }
        int l=(n->luma*value[0]+2048)>>12;
        int c=(n->chroma*value[1]+2048)>>12;
        int h=value[2]+adjust[0]*256/45;
        l=(l*(1600+adjust[2])+800)/1600;
        c=(c*(640+adjust[1])+320)/640;
        c=(c*(400+g[ALL_SAT]*edit)+200)/400;
        if(external) {
            l=n->luma+(l-n->luma)*strength/20;
            c=n->chroma+(c-n->chroma)*strength/20;
            h=h*strength/20;
        }
        prev=limit(n->hue+h,prev+1,65512+i);
        int len=i<16?16:8;
        u32 *v=out->planes+(i<16?i:96+i-16);
        v[0]=2048;v[len]=4096;v[2*len]=n->h;
        v[3*len]=limit(l,0,4095);v[4*len]=limit(c,0,8191);v[5*len]=prev;
    }
    /* Fade an SD curve with its LUT. Retain built-in black and slopes.
     * No second gamma on Standard, a neutral bank, or a 0% external LUT. */
    int mix=external?strength:20, sum=0, y=p->black, tone=p->black!=0;
    for(int i=0;i<17;i++) {
        int base=std_record.rec[72+i],s=base+((int)p->rec[72+i]-base)*mix/20;
        out->curve[17+i]=s;
        sum+=s*((i==0 || i==16)?1:2);
    }
    if(external) for(int i=16;i>=0 && sum!=4095;i--) {
        int weight=(i==0 || i==16)?1:2,s=out->curve[17+i];
        int delta=weight==1?4095-sum:(4095-sum)/2;
        delta=limit(delta,-s,255-s);
        out->curve[17+i]=s+delta;sum+=weight*delta;
    }
    for(int i=0;i<17;i++) tone|=out->curve[17+i]!=std_record.rec[72+i];
    out->curve[0]=tone;
    /* The standalone CEQ writer reuses its stack. Clearing the enable bit
     * alone leaves the preceding film's 33 curve words in the next packet. */
    if(!tone) {
        for(int i=1;i<34;i++) out->curve[i]=0;
    } else for(int i=0;i<16;i++) {
        out->curve[1+i]=y;
        y+=out->curve[17+i]+out->curve[18+i];
    }
    return 1;
}

static int matches(const struct profile *p) {
    /* grade_slot resolves a missing SD key to Standard, without changing
     * the saved setting. A later successful card load requests a fresh pass. */
    u32 mark=MARK;
    return p->key==mark || (p==&std_record && (mark>>24)==0x6c);
}

int isp1_prepare(const struct profile *p,const signed char *g,const volatile u32 *revision,int external) {
    if(!isp1_bound()) return 0;
    if(preparing) return 1;
    preparing=1;
    const struct layer *old=isp1_active;
    u32 stamp=*revision;
    if(old && old->profile==p && old->revision==stamp) {preparing=0;return 1;}
    struct layer *dst=old==layers?layers+1:layers;
    Grade snapshot;
    for(int i=0;i<TUNES;i++) snapshot[i]=g[i];
    dst->profile=p;dst->revision=stamp;
    int ok=compose(dst,p,snapshot,external);
    /* Both readers use the same uncached allocation. Publish the whole layer
     * with one aligned word, never write through another cache alias. */
    __asm__ volatile("" ::: "memory");
    if(ok && stamp==*revision && matches(p)) isp1_active=dst;
    preparing=0;
    return 1;
}

u32 isp1_ceq(void) {
    const struct layer *l=isp1_active;
    if(!l || l->profile->key!=MARK || l->profile->mode!=CURRENT) return 0;
    u32 mask=0;
    for(int i=0;i<2;i++) if(ceq_seen[i].profile==l->profile && ceq_seen[i].revision==l->revision) mask|=1u<<i;
    return mask;
}

u32 isp1_roll(void) {
    if(ROLL()) return 1;
    return (MEM32(0xc1411090u)>>24)==0x52 ? 2 : 0;
}

/* 0x41e6e8 packs two halfwords per word, except for y15 and slope16.
 * The enable and black level share word zero, written BEFORE the rest. */
static int tone_matches(const u32 *curve) {
    const volatile u32 *shadow=(const volatile u32 *)0x30211f88u;
    if(shadow[0]!=(curve[0]|(curve[1]<<16))) return 0;
    for(u32 i=1,j=2;i<18;i++) {
        u32 word=curve[j++];
        if(i!=8 && i!=17) word|=curve[j++]<<16;
        if(shadow[i]!=word) return 0;
    }
    return 1;
}

/* ip = published layer, r7 = CEQ block, r8 = enum, [sp+20] = original ctx.
 * Skip MAIN's resampler once: the data is already on its grid. Do not use
 * the ISP scratch stack. Keep all control words and scene processing. */
__asm__(
    ".text\n.balign 4\n.global isp1_eq\nisp1_eq:\n"
    "ldr r2,[sp,#20]\n ldr r0,[r2,#0x148]\n cmp r0,#1\n ldr r1,=ceq_seen\n"
    "addls r1,r1,r0,lsl #3\n mov r0,#0\n strls r0,[r1]\n"
    "ldr r0,[ip]\n ldr r0,[r0,#104]\n cmp r0,r8\n bne 4f\n"
    "ldr r0,[r2,#16]\n cmp r0,#5\n beq 4f\n"
    "ldr r0,=0xc09c3038\n ldr r0,[r0]\n cmp r0,#4\n bhi 4f\n"
    /* Mirror v149 roll_on(). Ending a roll leaves its 'R' and size intact. */
    "ldr r0,=0xc1411090\n ldr r0,[r0]\n lsr r1,r0,#24\n cmp r1,#0x52\n bne 3f\n"
    "tst r0,#3\n beq 3f\n tst r0,#0x7f0000\n bne 4f\n 3:\n"
    "add r0,ip,#8\n add r1,r7,#0x1c\n mov r2,#24\n"
    "1: ldmia r0!,{r3-r6}\n stmia r1!,{r3-r6}\n subs r2,r2,#1\n bne 1b\n"
    "sub r3,r1,r7\n cmp r3,#0x19c\n addeq r1,r7,#0x1b8\n moveq r2,#12\n beq 1b\n"
    "ldr r2,[r0],#4\n str r2,[r1],#4\n mov r2,#11\n"
    "2: ldmia r0!,{r3-r5}\n stmia r1!,{r3-r5}\n subs r2,r2,#1\n bne 2b\n"
    "ldr r2,[sp,#20]\n ldr r0,[r2,#0x148]\n cmp r0,#1\n ldr r1,=ceq_seen\n"
    "addls r1,r1,r0,lsl #3\n ldmia ip,{r3,r4}\n stmls r1,{r3,r4}\n"
    "cmp r0,#1\n beq 9f\n bhi ceq_end\n ldr r0,=monitor_ctx\n ldr r0,[r0]\n cmp r0,r2\n bne ceq_end\n"
    /* 0x4247f8 packs all 33 payload words even when the second curve is
     * disabled. Do not ship the file task's old stack as curve data. */
    "ldr r0,[r7,#0x4ac]\n cmp r0,#0\n bne 5f\n add r1,r7,#0x4b0\n mov r2,#33\n"
    "6: str r0,[r1],#4\n subs r2,r2,#1\n bne 6b\n"
    /* The stock 0x41daac writes hues in ascending index order. First
     * raise increasing nodes in descending order, including across 15/16.
     * The stock pass then only lowers nodes. Both passes keep ordered
     * endpoints ordered after each store. Only bank 0 shadow RAM. */
    "5: add r0,r7,#0x218\n ldr r1,=0x30211f28\n mov r2,#8\n bl 7f\n"
    "add r0,r7,#0xdc\n ldr r1,=0x30211de8\n mov r2,#16\n bl 7f\n"
    "add r0,r7,#0x278\n ldr r1,=0x30211f88\n mov r2,#8\n bl 7f\n"
    "add r0,r7,#0x19c\n ldr r1,=0x30211ea8\n mov r2,#16\n bl 7f\n"
    /* Use the unmodified, stackless f3 curve writer with enable clear.
     * Its normal invocation will enable the complete curve. */
    "ldr r0,=stage_tone\n ldr r0,[r0]\n cmp r0,#0\n beq 8f\n"
    "ldr r4,[r7,#0x278]\n cmp r4,#1\n bne 8f\n mov r1,#0\n str r1,[r7,#0x278]\n"
    "mov r0,r7\n bl tone_write\n str r4,[r7,#0x278]\n"
    "8: ldr r2,[sp,#20]\n b ceq_end\n"
    "7: ldr r3,[r0,#-4]!\n ldr r4,[r1,#-4]!\n cmp r3,r4\n strhi r3,[r1]\n"
    "subs r2,r2,#1\n bne 7b\n bx lr\n"
    /* The still gamma slot is released before review. Read it here,
     * after the matrix, C_SAT_C and gamma writers, without using SP. */
    "9: ldr r1,=pair\n ldr r0,[r1]\n cmp r0,#0\n beq ceq_end\n"
    "ldr r3,[r1,#32]\n cmp r3,#0\n bne ceq_end\n"
    "ldr r3,[r2,#0x178]\n ldr r4,[r2,#0x70]\n ldr r5,=0x30240730\n"
    "ldr r6,[r5,#4]\n ldr r5,[r5]\n lsr r5,r5,#16\n lsr r6,r6,#16\n"
    "add r1,r1,#36\n stmia r1!,{r3-r6}\n"
    "ldr r3,=0xc1573fb8\n ldr r3,[r3]\n ldr r4,=0x30249800\n sub r3,r3,r4\n"
    "lsr r3,r3,#10\n ldr r4,=0x30241170\n ldr r4,[r4]\n lsl r4,r4,#16\n lsr r4,r4,#16\n"
    "stmia r1,{r3,r4,r8}\n ldr r3,[r1,#-52]\n cmp r0,r3\n streq r0,[r1,#-20]\n b ceq_end\n"
    "4: mov r0,r8\n b le_old\n .ltorg\n"
);

/* Never invoke the full monitor initializer for a style edit. Build a local
 * context and use the same colour writers as the original monitor, bank 0. */
static int update_monitor(const struct layer *l) {
    const struct profile *p=l->profile;
    u32 stamp=l->revision;
    u32 ctx[0x17c/4];
    /* The factory initializer only writes the fields it needs. Do not let
     * a previous card job supply the gaps in our stack-local context. */
    for(volatile u32 *q=ctx;q<ctx+0x17c/4;q++) *q=0;
    ((void (*)(u32 *))0x3d8a08u)(ctx);
    if(ctx[4]==5) return 0;
    u32 mode=p->mode;
    ctx[0x148/4]=0;ctx[0x44/4]=mode;
    MONITOR_MODE=mode;
    u32 gamma=0xc0926000u+(mode>40?mode-39:p->matrices?1:0)*4096u;
    /* The exposure task can independently reload gamma. Do not use its
     * pointer as proof that the corresponding B matrix is already active. */
    if(matrix_base!=gamma || GAMMA_SLOT!=gamma>>2) {
        ((void (*)(u32,u32 *))0x3d748cu)(0,ctx);
        /* The full initializer mirrors B[1] in YUVHMF. The single matrix
         * writer alone leaves the previous film's coefficient there. */
        MEM32(0x30210eacu)=MEM32(0x30210cb0u)&0x7ffu;
        matrix_base=gamma;
    }
    if(GAMMA_SLOT!=gamma>>2) {
        u32 index=0;
        ((void (*)(u32,u32 *,u32 *))0x3d7714u)(0,&index,ctx);
    }
    /* A mode transition may bypass the CEQ override inside the writer. Do
     * not acknowledge this request based on an older copy of the same LUT. */
    if(l!=isp1_active || preparing || !matches(p) || mode!=CURRENT) return 0;
    stage_tone=l->curve[0] && !tone_matches(l->curve);
    ceq_seen[0].profile=0;
    monitor_ctx=ctx;
    ((void (*)(u32,u32 *))0x3d8110u)(0,ctx);
    monitor_ctx=0;
    if(ceq_seen[0].profile!=p || ceq_seen[0].revision!=stamp) return 0;
    ++isp1_updates;
    return 1;
}

static int ready(void) {
    u32 page=PAGE_NOW;
    return (page==PHOTO_PAGE || (page && MEM32(page)==0x4003)) && !MOVIE &&
        MEM8(0xc14c76d2u)==1 && !MEM32(0xc14098a0u) && (s32)MEM32(0xc1513908u)<=0 &&
        !MEM32(0xc1424b10u) && !MEM32(0xc1514764u) && MEM32(0xc09c3038u)<=4 &&
        MEM32(0xc14696e0u)!=5;
}

/* One on-demand sample, not a per-frame task. Count bright horizontal
 * peaks in 192 central rows and pairs spaced 6..12 rows apart. These are
 * measurements of the source, not a diagnosis of the panel or the scene. */
static int sample_ready(void) {
    return PAGE_NOW==PHOTO_PAGE && ready() && !queued && !preparing && serial==completed &&
           !MEM8(0xc14c8dccu) && !MEM32(0xc151475cu) && MEM8(0xc09b7ee8u) &&
           (MEM32(0x416d6c2cu)==1 || MEM32(0xc09c306cu)==1);
}

/* Mean of 16 x 16 pixel pairs in the central half of the live YUV image.
 * 256 means no stable frame. Never hold a frame across the exposure. */
static u32 meter(const volatile u32 *(*source)(void)) {
    const volatile u32 *src=source();
    if(!src) return 256;
    u32 ysum=0;
    for(u32 y=127;y<360;y+=15) for(u32 x=0;x<16;x++) {
        u32 v=src[y*360+90+((45*x+22)>>2)];
        ysum+=(v&255)+((v>>16)&255);
    }
    return src==source() && sample_ready()?(ysum+256)>>9:256;
}

void isp1_press(const volatile u32 *(*source)(void)) {
    if(!isp1_bound()) return;
    /* Disarm the preceding press before sampling. Only the next bank-1
     * read can publish this pair, not a later reconfiguration. */
    u32 next=pair[0]+1;
    pair[0]=0;
    pair[8]=0;
    if(!sample_ready()) return;
    pair[1]=meter(source);
    pair[2]=MEM32(0xc1406890u)&0x7fffffffu;
    pair[3]=MEM32(0xc14697d8u);
    pair[4]=MEM32(0x30210730u)>>16;
    pair[5]=MEM32(0x30210734u)>>16;
    pair[6]=(GAMMA_SLOT-(0xc0926000u>>2))>>10;
    pair[7]=MEM32(0x30211170u)&65535;
    pair[0]=next;
}

static u32 sample_rows(const volatile u32 *src) {
    u16 sums[16];
    u32 rows=0,pairs=0,prev=0,peak=0;
    for(u32 y=140;y<340;y++) {
        u32 sum=0,bright=0;
        for(u32 x=12;x<360;x+=48) {
            u32 v=src[y*360+x],l=((v&255)+((v>>16)&255))>>1;
            sum+=l;bright+=l>=208;
        }
        sums[y&15]=sum+(bright<<11);
        if(y<148) continue;
        u32 mid=sums[(y-4)&15],m=mid&2047;
        u32 hit=(mid>>11)>=4 && m>=sum+8*18 && m>=(sums[(y-8)&15]&2047)+8*18;
        rows+=hit;
        if(hit && !peak) {
            if(y-prev>=6 && y-prev<=12) pairs++;
            prev=y;
        }
        peak=hit;
    }
    return rows<<16|pairs;
}

static int shadow_matches(const struct layer *l) {
    if(!((MEM32(0x30210020u)&MEM32(0x30210024u))&(1u<<20)) || !tone_matches(l->curve)) return 0;
    for(u32 i=0;i<144;i++) {
        u32 a=i<96?0x30211d28u+4*i:0x30211ec8u+4*(i-96);
        if(MEM32(a)!=l->planes[i]) return 0;
    }
    return l==isp1_active && !preparing && matches(l->profile) && l->profile->mode==CURRENT;
}

void isp1_status(size_t *p,void (*text)(size_t *,const char *),void (*num)(size_t *,u32),
                 const volatile u32 *(*source)(void)) {
    int bound=isp1_bound();
    text(p,",\"hud\":40,\"isp\":");num(p,bound);
    text(p,",\"updates\":");num(p,isp1_updates);
    text(p,",\"roll\":");num(p,isp1_roll());
    text(p,",\"ceq\":");num(p,isp1_ceq());
    if(!bound || !sample_ready()) return;
    u32 snapshot[16];
    for(u32 i=0;i<16;i++) snapshot[i]=pair[i];
    if(snapshot[0] && snapshot[8]==snapshot[0] && snapshot[8]==pair[8] && snapshot[0]==pair[0]) {
        text(p,",\"pre\":[");
        for(u32 i=0;i<16;i++) {
            if(i) text(p,i==8?"],\"shot\":[":",");
            if((i==6 || i==13) && snapshot[i]>9) snapshot[i]=255;
            num(p,snapshot[i]);
        }
        text(p,"]");
    }
    text(p,",\"liveY\":");num(p,meter(source));
    const struct layer *l=isp1_active;
    if(l) {text(p,",\"shadow\":");num(p,shadow_matches(l));}
    text(p,",\"nr\":");num(p,(MEM32(0x30210020u)>>6)&1);
    text(p,",\"ygam\":");num(p,MEM32(0x30211f88u)&1);
    const volatile u32 *src=source();
    if(!src) return;
    u32 sample=sample_rows(src);
    if(!sample_ready() || src!=source()) return;
    text(p,",\"lines\":");num(p,sample>>16);
    text(p,",\"bands\":");num(p,sample&65535);
}

static void retry(u32 token) {
    if(token!=serial || !ready()) return;
    if(retry_token!=token) {retry_token=token;failures=0;}
    if(++failures>=3) completed=token;
    else changed_at=now_ms();
}

static void refresh(u32 *arg) {
    u32 token=*arg;
    if(token==serial && token!=completed && ready()) {
        u32 slot=slot_now();
        if(slot>4 || ROLL()) completed=token;
        else {
            converter(0x69,slot);
            const struct layer *l=isp1_active;
            if(token!=serial || !ready()) {queued=0;return;}
            if(!preparing && l && matches(l->profile) && CURRENT==l->profile->mode && update_monitor(l)) {
                completed=token;
            } else {
                /* Retry a transient conversion mismatch, never flood the
                 * card worker with an invalid setting on every UI tick. */
                retry(token);
            }
        }
    }
    queued=0;
}

void isp1_request(u32 immediate) {
    changed_at=now_ms()-(immediate?64:0);
    ++serial;
}

void isp1_tick(void) {
    u32 token=serial;
    if(token==completed || queued) return;
    u32 age=now_ms()-changed_at;
    /* A JPEG may take several seconds to drain. Never drop a committed
     * grade just because the review ran longer than the wheel debounce. */
    if(age<64 || !ready() || token!=serial) return;
    queued=1;
    if(file_job(refresh,&token,4)!=0) {retry(token);queued=0;}
}
