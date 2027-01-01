/* JPEG aspect extensions on v149. Only the native four codes reach property 3. */
#include "../module/mod.h"
#include "ratio.h"
extern u32 get_prop(u32);
extern s32 whole_file(char *,const void *,u32);
extern void osd_fill_rows(volatile u8 *,u32,u32,u8);
#define PAIR(a,b) ((a)*65536u+(b))
#define RATIO_FILE "\\M1RATIO.BIN"
static const u32 built[]={PAIR(400,300),PAIR(300,200),PAIR(1600,900),PAIR(100,100),
    PAIR(239,100),PAIR(185,100),PAIR(200,100),PAIR(166,100),PAIR(137,100),PAIR(271,100)};
static struct list {u32 magic,count,items[10],sum;} saved;
static volatile u32 generation;
static u32 protected_file;
volatile u32 ratio_choice;
u32 ratio_count(void) {return RATIO_BASE+saved.count;}
static u32 value(u32 i) {return i<RATIO_BASE?built[i]:i<ratio_count()?saved.items[i-RATIO_BASE]:0;}
static int valid(u32 v) {
    u32 a=v>>16,b=v&65535;
    return a && b && a<=9999 && b<=9999 && a<=4*b && b<=3*a;
}
static u32 check(const struct list *p) {
    u32 n=p->magic+p->count;
    for(int i=0;i<10;i++) n=n*33+p->items[i];
    return n;
}
void ratio_load(void) {
    u32 f[4]={0};struct list data;
    if(file_open(f,RATIO_FILE,0)) return;
    protected_file=1;
    int ok=file_size(f)==sizeof data && !file_read(f,&data,sizeof data) && f[3]==sizeof data;
    file_close(f);
    if(!ok || data.magic!=0x3152414d || data.count>10 || data.sum!=check(&data)) return;
    for(u32 i=0;i<data.count;i++) if(!valid(data.items[i])) return;
    saved=data;
    protected_file=0;
}
static void store(u32 *arg) {
    if(*arg!=generation || protected_file)return;
    struct list data=saved;
    data.magic=0x3152414d;data.sum=check(&data);
    if(*arg!=generation || data.count>10)return;
    whole_file(RATIO_FILE,&data,sizeof data);
}
static void save(void) {u32 arg=++generation;file_job(store,&arg,4);}
static u32 decimal(const char **s) {
    const char *p=*s;u32 n=0;
    if(*p<'0'||*p>'9') return 0;
    while(*p>='0' && *p<='9') {n=n*10+*p++-'0';if(n>99)return 0;}
    n*=100;
    if(*p=='.') {
        p++;if(*p<'0'||*p>'9') return 0;
        n+=10*(*p++-'0');if(*p>='0' && *p<='9') n+=*p++-'0';
    }
    *s=p;return n;
}
u32 ratio_parse(const char *s) {
    u32 a=decimal(&s);if(!a || *s++!=':')return 0;
    u32 b=decimal(&s),v=PAIR(a,b);return !*s && valid(v)?v:0;
}
static char *part(char *s,u32 n,int fixed) {
    if(n>=1000)*s++='0'+n/1000;
    *s++='0'+n/100%10;
    if(fixed || n%100) {*s++='.';*s++='0'+n/10%10;if(fixed || n%10)*s++='0'+n%10;}
    return s;
}
void ratio_text(char *s,u32 i) {
    u32 v=value(i);s=part(s,v>>16,i>=4 && i<10);*s++=':';*part(s,v&65535,0)=0;
}
int ratio_add(u32 v) {
    if(!valid(v))return -1;
    for(u32 i=0;i<ratio_count();i++) {
        u32 w=value(i);if((v>>16)*(w&65535)==(w>>16)*(v&65535))return i;
    }
    if(saved.count>=10 || protected_file)return -1;
    generation++;
    saved.items[saved.count++]=v;save();return ratio_count()-1;
}
int ratio_delete(u32 i) {
    if(i<10 || i>=ratio_count())return 0;
    generation++;
    if(ratio_choice==i)ratio_choice=0;else if(ratio_choice>i)ratio_choice--;
    for(u32 k=i-10;k+1<saved.count;k++)saved.items[k]=saved.items[k+1];
    saved.items[--saved.count]=0;save();return 1;
}
u32 ratio_active(void) {
    static const u8 order[]={0,2,1,3};
    u32 prop=get_prop(3),i=ratio_choice;
    if(!prop && i>=4 && i<ratio_count() && !get_prop(8) && !((u32 (*)(void))0x15e6a75u)())return i;
    return order[prop&3];
}
/* Crop the longer axis only. JPEG width must be a multiple of 16 and
 * height a multiple of 8; the LCD uses even pixels. */
static void fit(u32 v,u32 *w,u32 *h,u32 align) {
    u32 a=v>>16,b=v&65535;
    if(!a || !b)return;
    if(*w*b>*h*a)*w=((*h*a/b+align/2)/align)*align;
    else {if(align==16)align=8;*h=((*w*b/a+align/2)/align)*align;}
}
void ratio_mask(volatile u8 *p) {
    static u32 previous;
    u32 i=ratio_active(),w=640,h=480;
    if(previous && i<4) {
        u32 x=previous>>16,y=previous&65535;
        if(y){osd_fill_rows(p,720,y,0x18);osd_fill_rows(p+(480-y)*720,720,y,0x18);}
        if(x){osd_fill_rows(p, x,480,0x18);osd_fill_rows(p+720-x,x,480,0x18);}
        previous=0;
    }
    if(i<4)return;
    fit(value(i),&w,&h,2);
    u32 x=w<640?(720-w)/2:0,y=(480-h)/2,next=PAIR(x,y);
    if(previous && previous!=next) {
        u32 ox=previous>>16,oy=previous&65535;
        if(oy>y){osd_fill_rows(p,720,oy,0x18);osd_fill_rows(p+(480-oy)*720,720,oy,0x18);}
        if(ox>x){osd_fill_rows(p,ox,480,0x18);osd_fill_rows(p+720-ox,ox,480,0x18);}
    }
    if(y){osd_fill_rows(p,720,y,0x16);osd_fill_rows(p+(480-y)*720,720,y,0x16);}
    if(x){osd_fill_rows(p,x,480,0x16);osd_fill_rows(p+720-x,x,480,0x16);}
    previous=PAIR(x,y);
}

volatile u32 digital_zoom;
u32 photo_zoom(void) {
    u32 z=digital_zoom;
    if(!z || z>ZOOM_LIMIT || get_prop(8) || ((u32 (*)(void))0x15e6a75u)())return 0;
    return z;
}

/* Tag each exposure by v149's photo-info pointer, not the current dial. */
static volatile struct {u32 info,pair;} shots[16];
static volatile u8 zooms[16];
static u32 seq;
void ratio_shot(u32 info) {
    ((void (*)(u32))0x15e12bcu)(info);
    u32 i=ratio_choice,k=seq++%16;
    for(int j=0;j<16;j++)if(shots[j].info==info)shots[j].info=0;
    shots[k].info=0;
    shots[k].pair=i>=4 && ratio_active()==i?value(i):0;
    zooms[k]=photo_zoom();
    shots[k].info=info;
}
#define R(o) MEM32(rec+(o))
static int shot(u32 rec) {
    u32 info=rec?R(0xa50):0;
    if(info)for(int j=0;j<16;j++)if(shots[j].info==info && (shots[j].pair || zooms[j]))return j;
    return -1;
}
static void desc(u32 p,u32 w,u32 h,u32 line,u32 rows) {
    MEM32(p+8)=w;MEM32(p+12)=h;MEM32(p+16)=line;MEM32(p+20)=rows;
    MEM32(p+24)=((line-w)/2)&~1u;MEM32(p+28)=(rows-h)/2;
}
typedef s32 (*scale_fn)(u32,u32,u32,u32,u32,u32,u32,u32,u32,u32,u32,u32);
u32 ratio_dev(u32 rec,u32 again) {
    int k=shot(rec);
    if(k<0)return ((u32 (*)(u32,u32))0x15e2118u)(rec,again);
    u32 z=zooms[k],v=shots[k].pair;
    u32 w=R(0x228),h=R(0x22c),cw=w,ch=h,pw=R(0x148),ph=R(0x14c);
    if(!R(0x4c)||!R(0x118c)||R(0x220)!=2||w<640||w>8192||!h||h>6144||
       R(0x230)!=w||R(0x234)!=h||!pw||!ph||pw>1920||ph>1440||
       (v && (w*3!=h*4||pw*3!=ph*4))||
       !R(0x1150)||!R(0x1154)||!R(0x1158)||R(0x318)!=160||R(0x31c)!=120)return 0;
    if(v){fit(v,&cw,&ch,16);fit(v,&pw,&ph,16);}
    if(z){
        cw=((2*cw/(2+z)+8)&~15u);
        ch=((2*ch/(2+z)+4)&~7u);
    }
    u32 buf=R(0x1158)&0x1fffffffu;
    if((buf&3)||buf<0x1000000u||buf>0x20000000u-160*120*2)return 0;
    if(cw>w||ch>h||pw>R(0x150)||ph>R(0x154)||!cw||!ch||!pw||!ph)return 0;
    if(((scale_fn)0x15e2020u)(R(0x1150),w,h,((w-cw)/2)&~1u,(h-ch)/2,cw,ch,R(0x1154),pw,0,pw,ph))return 0;
    desc(rec+0x220,cw,ch,w,h);desc(rec+0x140,pw,ph,pw,ph);
    if(!v)v=PAIR(w,h);
    u32 qw=720,qh=480,tw=160,th=120;fit(v,&qw,&qh,2);fit(v,&tw,&th,4);
    desc(rec+0xd0,qw,qh,720,480);desc(rec+0x308,tw,th,160,120);
    volatile u32 *thumb=(volatile u32 *)((R(0x1158)&0x1fffffff)+0x40000000u);
    for(int j=0;j<80*120;j++)thumb[j]=0x80008000;
    return 1;
}
static int cropped(u32 rec) {
    return R(0xbf4)==2 && (R(0xbfc)<R(0xc04)||R(0xc00)<R(0xc08)) && shot(rec)>=0;
}
void ratio_date(u32 rec) {
    u32 addr=R(0xbf0);
    if(cropped(rec))R(0xbf0)=addr+2*R(0xc10)*R(0xc04);
    ((void (*)(u32))0x15e1408u)(rec);
    R(0xbf0)=addr;
}
void ratio_enc(u32 rec) {
    if(!cropped(rec)){((void (*)(u32))0x15e2378u)(rec);return;}
    /* Reuse half_main's one-shot descriptor and restoration in the encoder. */
    MEM8(0x416d42c4u)=0;
    for(u32 i=0;i<6;i++)MEM32(0x416d42c8u+4*i)=R(0xbfc+4*i);
    MEM32(0x416d42e0u)=rec;R(0xbfc)=R(0xc04);R(0xc00)=R(0xc08);
    MEM8(0x416d42c4u)=1;
}
