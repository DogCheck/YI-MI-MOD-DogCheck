/* M1 live focus monitor. The screen task owns all pixel writes. */
#include "soft_peak.h"
#if LUT_TNCS == 59
#include "ratio.h"
#endif
#define HOT static inline __attribute__((always_inline))
#define PERIODIC 0x12aab8u
#define PLANE4 0xcd1600u
#define HUD_WORD 0xc86000u
volatile u32 peak_last,peak_last_marks;
static u32 target;
#define STRIDE 360
extern u32 get_prop(u32);
volatile u32 sp_on,sp_color,sp_level,sp_ready,sp_frames,sp_marks;
volatile u32 sp_state,sp_cost,sp_wait_ms;
const u8 sp_ink[5]={0xed,0xdc,0xea,0xf3,0xdb};
static u32 previous,started;
#ifdef SP3_FAST
volatile u32 sp_gap_ms;
#define OWN ((volatile u32 *)0x4164c660u)
_Static_assert(0x4164c660u+120*6*4<=0x4164d1b0u,"OSD ownership map");
#endif

u32 sp_focus(void) {
    if(get_prop(11)!=1) return 1;
    return get_prop(13)?2:0;
}

typedef const volatile u32 *Pixels;
HOT int left(u32 v) {return (v>>16)&255;}
HOT int right(u32 v) {return v&255;}
HOT int mean(u32 v) {return (left(v)+right(v))>>1;}
HOT int distance(int a,int b) {int d=a-b;return d<0?-d:d;}
HOT int max2(int a,int b) {return a>b?a:b;}

/* abs(mean(a) - mean(b)). Keep the sum in the high halfword. Under -Oz
 * Clang otherwise synthesizes two multiplies by 65537 on this ARM core. */
HOT int contrast(u32 a,u32 b) {
    u32 x=a&0x00ff00ffu,y=b&0x00ff00ffu;
    __asm__("add %0,%0,%0,lsl #16\n add %1,%1,%1,lsl #16\n"
            "mov %0,%0,lsr #17\n subs %0,%0,%1,lsr #17\n rsbmi %0,%0,#0"
            : "+&r"(x), "+r"(y) : : "cc");
    return x;
}

/* Estimate edge concentration on the dominant axis. A broad ramp may
 * span the full tonal range but has no single steep transition. */
static int detail(Pixels p,int ratio,int x,int y) {
    u32 c=*p;
    int jump,span;
    if(x>=y) {
        u32 a=p[-1],b=p[1];
        int l=max2(distance(left(a),right(a)),distance(right(a),left(c)));
        int r=max2(distance(left(b),right(b)),distance(right(c),left(b)));
        jump=max2(max2(l,r),distance(left(c),right(c)));
        span=max2(x,distance(left(p[-2]),right(p[2])));
    } else {
        u32 t=p[-2*STRIDE],d=p[2*STRIDE];
        int up=mean(p[-STRIDE]),mid=mean(c),down=mean(p[STRIDE]);
        jump=max2(max2(distance(mean(t),up),distance(up,mid)),
                  max2(distance(mid,down),distance(down,mean(d))));
        span=max2(y,distance(mean(p[-4*STRIDE]),mean(p[4*STRIDE])));
    }
    return jump*32>=span*ratio;
}

/* Four register arguments on ARM. Only candidates fetch detail samples. */
HOT int candidate(Pixels p,int x,int floor,int ratio) {
    u32 t=p[-2*STRIDE],d=p[2*STRIDE];
    int y=contrast(t,d);
    if(x<floor && y<floor) return 0;
    return detail(p,ratio,x,y);
}

HOT int edge(Pixels p,int floor,int ratio) {
    u32 a=p[-1],b=p[1];
    return candidate(p,contrast(a,b),floor,ratio);
}

HOT int packed_mean(u32 v) {
    v&=0x00ff00ffu;
    __asm__("add %0,%0,%0,lsl #16" : "+r"(v));
    return v>>17;
}

/* A normal scan advances by two or three source words. Retain one
 * horizontal mean in a register, within this row and 32-cell span only. */
static u32 scan_normal(Pixels row,u32 pos,u32 step,u32 count,int floor,int ratio) {
    u32 hits=0,phase=pos&2047;
    Pixels p=row+(pos>>11);
    int a=packed_mean(p[-1]);
    step-=4096;
    for(u32 bit=1;count;--count,bit<<=1) {
        int b=packed_mean(p[1]);
        int hit=candidate(p,distance(a,b),floor,ratio);
        phase+=step;
        if(phase>=2048) {
            phase-=2048;
            b=packed_mean(p[2]);
            if(!hit && p<row+357) hit=candidate(p+1,distance(packed_mean(*p),b),floor,ratio);
            p++;
        }
        if(hit) hits|=bit;
        p+=2;
        a=b;
    }
    return hits;
}

/* A source word covers two pixels. Only zoomed rows can reuse a word. */
static u32 scan_word(Pixels row,u32 pos,u32 step,u32 count,int floor,int ratio) {
    u32 hits=0;
    if(step<2048) {
        u32 bit=1;
        while(count) {
            u32 sx=pos>>11;
            u32 start=bit;
            do {
                pos+=step;bit<<=1;
            } while(--count && pos>>11==sx);
            if(edge(row+sx,floor,ratio)) hits|=bit-start;
        }
    } else if(step<4096 || step>=8192) {
        /* Neighbouring samples can never be three words apart here. */
        for(u32 bit=1;count;--count,bit<<=1,pos+=step)
            if(edge(row+(pos>>11),floor,ratio)) hits|=bit;
    } else if(step<=6144) {
        return scan_normal(row,pos,step,count,floor,ratio);
    } else {
        for(u32 i=0;i<count;i++) {
            u32 sx=pos>>11;pos+=step;
            if(edge(row+sx,floor,ratio) ||
               ((pos>>11)==sx+3 && sx<357 && edge(row+sx+1,floor,ratio))) hits|=1u<<i;
        }
    }
    return hits;
}

struct window {u32 x,y,w,h,sx,sy,dx,dy;};
static int scaler(struct window *v) {
    u32 h=MEM32(0x301900a0u),k=MEM32(0x301900a4u);
    v->x=(h>>16)-26;v->y=(k>>16)-14;
    v->w=h&65535;v->h=k&65535;
    v->sx=MEM32(0x30190084u);v->sy=MEM32(0x30190088u);
    v->dx=MEM32(0x301900a8u)&65535;v->dy=MEM32(0x301900acu)&65535;
    u32 low=MEM8(0xc1514764u)-1u<5?96:384;
#if LUT_TNCS == 59
    if(digital_zoom) low=96;
#endif
    return v->x<=240 && v->y<=120 && v->w<720 && v->h<=481 &&
        v->sx<720*1024 && v->sy<480*1024 && v->dx>=low && v->dy>=low &&
        v->dx<=16384 && v->dy<=16384;
}

/* One word of ownership per 32 cells. Never erase a replaced widget. */
static u32 merge(volatile u32 *line,u32 index,u32 hits,u32 tag) {
#ifdef SP3_FAST
    u32 owned=OWN[index];
#else
    u32 owned=previous?(index%6==5?0xfffffu:~0u):0;
#endif
    u32 keep=0,n=0;
    /* The last word of each 180-cell row has only 20 valid bits. */
    u32 bits=hits|owned;
    if(index%6==5) bits&=0xfffffu;
    for(;bits;bits&=bits-1) {
        u32 bit=bits&-bits,i=31-__builtin_clz(bit);
        u32 v=line[i],bg=v>>24,blank=bg*0x01010101u;
        if(bg!=20 && bg!=24 && bg!=249) continue;
        if(v!=blank && (!(owned&bit) || (v&0xffffff)!=previous)) continue;
        u32 next=blank;
        if(hits&bit) {keep|=bit;n++;next=(bg<<24)|tag;}
        if(next!=v) line[i]=next;
    }
#ifdef SP3_FAST
    if(owned!=keep) OWN[index]=keep;
#endif
    return n;
}

__attribute__((noinline)) static u32 sp_edges(volatile u32 *out,Pixels src,u32 ink,u32 level) {
    static const u8 threshold[]={64,49,35,24,16};
    static const u8 density[]={23,21,18,16,14};
    struct window v;
    if(src && !scaler(&v)) {src=0;sp_state=6;}
    u32 tag=0xf90000u+ink*257,n=0;
    /* Cache the packed source coordinates once per frame. */
    static const u32 width=180;
    u32 first=width,last=0,origin=0;
    if(src) for(u32 i=0;i<width;i++) {
        u32 x=i*4-v.x;
        if(x>=v.w) continue;
        u32 pos=v.sx+(x+1)*v.dx;
        if((pos>>11)-2u>=356u) continue;
        if(first==width) {first=i;origin=pos;}
        last=i+1;
    }
    /* Magnification can map several cells to the same source sample. Cache
     * only detection, never the OSD contents or data from another frame. */
    Pixels last_row=0;
    u32 words[6];
    for(u32 y=0;y<480;y+=4) {
        Pixels row=0;
        if(src && y-v.y<v.h) {
            u32 sy=(v.sy+(y-v.y)*v.dy)>>10;
            if(sy-4u<472u) row=src+sy*STRIDE;
        }
        for(u32 base=0;base<width;base+=32) {
            u32 hits=0,limit=last<base+32?last:base+32;
            if(row && row==last_row) hits=words[base/32];
            else if(row) {
                u32 start=base>first?base:first;
                if(start<limit) {
                    u32 step=4*v.dx,pos=origin+(start-first)*step;
                    hits=scan_word(row,pos,step,limit-start,threshold[level],density[level])<<(start-base);
                }
                words[base/32]=hits;
            }
            if(hits || previous) n+=merge(out+y*180+base,y/4*6+base/32,hits,tag);
        }
        last_row=row;
    }
    previous=n?tag:0;
    return n;
}

Pixels sp_source(void) {
    u32 w=0,h=0;
    frame_size(&w,&h,0);
    if(w!=720 || h!=480 || MEM32(0x30190080u)!=STRIDE) return 0;
    u32 addr=cur_frame();
    switch(addr) {
    case 0xd68400:case 0xf62c00:case 0x115d400:case 0x1357c00:
        return (Pixels)(VIEW+4*addr);
    default:return 0;
    }
}

static u32 eligibility(u32 fn,u32 *plane) {
    if(!sp_on) return 3;
#ifdef LUT_PAGE
    extern int lut_live_view(void);
    int live=lut_live_view();
    if(!live) return 3;
    if(live==2) {*plane=1;return sp_focus();}
    if(MEM8(0xc09b2c43u)>=4) return 3;
    if(fn!=PERIODIC && !sp_wait_ms && MEM32(0xc09c306cu)!=1) return 3;
#else
    if(PAGE_NOW!=PHOTO_PAGE || MOVIE || !MEM8(0xc14c76d2u) || !MEM8(0xc1513614u) ||
       MEM8(0xc14c8dccu) || MEM32(0xc1513908u) || MEM32(0xc151475cu) || MEM32(0xc15147b8u) ||
       MEM32(0xc1424b10u) || MEM32(0x416d6c2cu)!=1 || MEM32(0xc15147b4u) ||
       MEM8(0xc1514787u) || MEM32(0xc15147c0u)==2) return 3;
#endif
    return sp_focus();
}

__attribute__((used,noinline)) static void sp_post(u32 fn) {
#if LUT_TNCS == 59
    /* The shutdown callback replaces every plane, including any old marks. */
    if(fn==0x15f869du) {previous=0;sp_wait_ms=0;return;}
#endif
    u32 plane=4,now=0;
    u32 reason=eligibility(fn,&plane);
    Pixels input=0;
    if(!reason) {
        now=now_ms();
        if(plane==target && fn==PERIODIC && sp_wait_ms && now-started<16) return;
#ifdef SP3_FAST
        sp_gap_ms=sp_wait_ms?now-started:0;
#endif
        started=now;input=sp_source();
        if(!input) reason=4;
    }
    sp_state=reason;sp_wait_ms=0;
    if(!input && !previous) return;
    if(MEM32(0xc09d0628u)!=720 || MEM32(0xc09d062cu)!=480) {
        sp_state=5;return;
    }
    if(previous && (!input || plane!=target)) {
        u32 old=target==1?HUD_WORD:PLANE4;
        if(plane_word(target)!=old) {sp_state=5;return;}
        sp_marks=sp_edges((volatile u32 *)(VIEW+4*old),0,0,0);
        MEM32(0xc1417dc8u)|=1u<<(target-1);
    }
    if(!input) return;
    u32 addr=plane==1?HUD_WORD:PLANE4;
    if(plane_word(plane)!=addr) {sp_state=5;return;}
    target=plane;
    u32 was=previous,color=sp_color,level=sp_level;
    sp_marks=sp_edges((volatile u32 *)(VIEW+4*addr),input,sp_ink[color<5?color:0],level<5?level:2);
    if(was || sp_marks) MEM32(0xc1417dc8u)|=1u<<(plane-1);
    if(plane==1) {peak_last=sp_state;peak_last_marks=sp_marks;}
    if(sp_state) return;
    u32 cost=now_ms()-now;
    sp_cost=cost;sp_frames++;
#ifdef SP3_FAST
    sp_wait_ms=cost>82?150:cost>60?52:cost>47?24:cost>36?12:cost>26?8:
        plane==1?(cost<15?20-cost:5):5;
#else
    sp_wait_ms=cost>80?165:cost>55?99:cost>32?66:33;
#endif
}

/* v149 screen commit ABI: r4 callback, r6 dirty mask pointer. */
__asm__(".text\n.balign 4\n.global sp_post_v\nsp_post_v:\n"
        "push {r0-r3,ip,lr}\n mov r0,r4\n bl sp_post\n pop {r0-r3,ip,lr}\n"
        "ldr r0,[r6]\n bx lr\n");
