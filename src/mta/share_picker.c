/* Native 3.2-f3 playback DCF index and embedded JPEG thumbnails. */
#include "../module/xh.h"
#include "mta_crypto.h"
#include "share_picker.h"
#include "tjpgd.h"

#define DCF_CURSOR MEM32(0xC14093C4u)
#define DCF_LOCAL  MEM32(0xC14093E8u)
#define DCF_COUNT  MEM32(0xC1409408u)
#define DCF_FOLDER ((volatile const char *)0xC14038D4u)
#define PB_CURRENT MEM32(0xC144B938u)

static void dcf_position(u32 index) {
    DCF_CURSOR=index;
    ((void (*)(int))0xF6D2Cu)(index);
    ((void (*)(void))0xF6DF0u)();
}

static int dcf_part(char *out, volatile const char *src) {
    int i=0;
    while (i<8 && src[i] && src[i]!=' ') {
        unsigned char c=src[i];
        if (!((c>='0' && c<='9') || ((c|32)>='a' && (c|32)<='z') || c=='_')) return 0;
        out[i++]=c;
    }
    return i;
}

/* Mirror the stock file-task lookup: global position selects a folder,
 * but the 8.3 entry number is relative to that folder. */
static void list_page(u32 epoch, u32 first, u32 total) {
    u32 saved=DCF_CURSOR;
    mta_memset(PICK->path,0,sizeof(PICK->path));
    if (!total || total!=DCF_COUNT || saved>=total) return;
    for (u32 i=0;i<SHARE_TILES && first+i<total && PICK->epoch==epoch;i++) {
        char entry[20]={0}, folder[8], name[8];
        dcf_position(total-1-first-i);
        if (DCF_LOCAL>=total) continue;
        ((void (*)(char *,int))0x2BFF0u)(entry,DCF_LOCAL);
        if ((entry[8]|32)!='j' || (entry[9]|32)!='p' || (entry[10]|32)!='g') continue;
        int n=dcf_part(name,entry);
        if (!n || dcf_part(folder,DCF_FOLDER)!=8) continue;
        char *p=PICK->path[i];
        mta_memcpy(p,"\\DCIM\\",6);
        mta_memcpy(p+6,folder,8);
        p[14]='\\';
        mta_memcpy(p+15,name,n);
        p[15+n]='.';
        mta_memcpy(p+16+n,entry+8,3);
    }
    dcf_position(saved);
}

typedef struct {
    u32 fh[4], left, at, available;
    u8 *pixels;
} thumb_input;

static size_t thumb_read(JDEC *jd, uint8_t *out, size_t len) {
    thumb_input *in=jd->device;
    u8 *block=(u8 *)SHARE_BLOCK;
    u32 done=0;
    while (done<len) {
        if (in->at==in->available) {
            u32 ask=in->left>THUMB_INPUT ? THUMB_INPUT : in->left;
            in->fh[3]=0;
            if (!ask || file_read(in->fh,block,ask) || !in->fh[3] || in->fh[3]>ask) break;
            in->at=0;
            in->available=in->fh[3];
            in->left-=in->available;
        }
        u32 n=in->available-in->at;
        if (n>len-done) n=len-done;
        if (out) mta_memcpy(out+done,block+in->at,n);
        in->at+=n;
        done+=n;
    }
    return done;
}

static int thumb_out(JDEC *jd, void *buf, JRECT *r) {
    thumb_input *in=jd->device;
    const u8 *src=buf;
    if (r->right>=80 || r->bottom>=60 || (r->left&3) || (r->right&3)!=3) return 0;
    /* Half-size JPEG blocks contain multiples of four pixels. Keep both
     * halves of each 24-bit group independent of MCU delivery order. */
    for (unsigned y=r->top;y<=r->bottom;y++) {
        for (unsigned x=r->left;x<=r->right;x+=4,src+=4) {
            u8 *dst=in->pixels+y*30+(x/8)*3;
            unsigned v=(src[0]>>5)|(src[1]>>5)<<3|(src[2]>>5)<<6|(src[3]>>5)<<9;
            if(x&4) {dst[1]=(dst[1]&15)|(v<<4);dst[2]=v>>4;}
            else {dst[0]=v;dst[1]=(dst[1]&240)|(v>>8);}
        }
    }
    return 1;
}

static int thumbnail(unsigned slot) {
    thumb_input in={0};
    JDEC jd;
    int ok=0;
    if (!PICK->path[slot][0] || file_open(in.fh,PICK->path[slot],0)) return 0;
    /* M1 APP1 embeds the 160x120 thumbnail at 0x4000. Never decode the
     * full-size photo or scan through its Live trailer on a miss. */
    u32 res[2];
    in.fh[1]=0x4000u;
    in.fh[2]=0;
    in.left=0x6808u-0x4000u;
    in.pixels=PICK->pixels[slot];
    if (!file_seek(in.fh,0,res)) {
        jd.device=&in;
        u8 sig[2];
        if (thumb_read(&jd,sig,2)==2 && sig[0]==0xff && sig[1]==0xd8 && in.at==2) {
            in.at=0;
            ok=jd_prepare(&jd,thumb_read,(void *)(SHARE_BLOCK+THUMB_INPUT),THUMB_POOL,&in)==JDR_OK &&
               jd.width==160 && jd.height==120 && jd_decomp(&jd,thumb_out,1)==JDR_OK;
        }
    }
    file_close(in.fh);
    return ok;
}

/* One outstanding job. A swipe only invalidates the old epoch; no GUI
 * callback reads a tile until its worker has published the whole tile. */
static void share_worker(u32 *arg) {
    u32 epoch=arg[0], first=arg[1], total=arg[2], i=arg[3];
    if (!i && PICK->epoch==epoch) list_page(epoch,first,total);
    for (unsigned end=i+2;i<end && i<SHARE_TILES && first+i<total && PICK->epoch==epoch;i++) {
        PICK->image[i]=thumbnail(i);
        if (PICK->epoch!=epoch) break;
        __asm__ volatile("" ::: "memory");
        PICK->ready=i+1;
        PICK->published=epoch;
    }
    PICK->busy=0;
}

void share_tick(void) {
    u32 epoch=PICK->epoch;
    if (PICK->busy) return;
    u32 next=PICK->published==epoch ? PICK->ready : 0;
    u32 args[]={epoch,PICK->page*SHARE_TILES,PICK->total,next};
    if (next>=SHARE_TILES || args[1]+next>=args[2]) return;
    PICK->busy=1;
    if (file_job(share_worker,args,sizeof(args))) PICK->busy=0;
}

void share_page(int direction) {
    if (direction<0 && PICK->page) PICK->page--;
    else if (direction>0 && (PICK->page+1)*SHARE_TILES<PICK->total) PICK->page++;
    else if (direction) return;
    PICK->epoch++;
    PICK->drawn=0;
    share_tick();
}

void share_open(void) {
    u32 total=DCF_COUNT, current=PB_CURRENT;
    PICK->total=total<=9999999u ? total : 0;
    PICK->page=current<PICK->total ? (total-1-current)/SHARE_TILES : 0;
    PICK->count=0;
    share_page(0);
}

unsigned share_mark(unsigned slot) {
    for (unsigned i=0;i<PICK->count;i++)
        if (!mta_memcmp(PICK->path[slot],PICK->selected[i],sizeof(share_path))) return i+1;
    return 0;
}

void share_toggle(unsigned slot) {
    if (PICK->published!=PICK->epoch || slot>=SHARE_TILES || slot>=PICK->ready || !PICK->path[slot][0]) return;
    unsigned mark=share_mark(slot);
    if (mark) {
        for (unsigned i=mark;i<PICK->count;i++)
            mta_memcpy(PICK->selected[i-1],PICK->selected[i],sizeof(share_path));
        PICK->count--;
    } else if (PICK->count<SHARE_LIMIT) {
        mta_memcpy(PICK->selected[PICK->count++],PICK->path[slot],sizeof(share_path));
    }
}
