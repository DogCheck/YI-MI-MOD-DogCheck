/* V41 places these helpers next to the ISP adapter; older builds link them
 * with the HUD. The eight-byte on-card records are unchanged. */
#include "../module/mod.h"
#include "lut_profile.h"
#ifdef SHARE_END
#include "share_picker.h"
#endif

u32 photo_id(const volatile u8 *dir,const volatile u8 *name) {
    u32 hash=5381;
    for(int i=0;i<8;i++) hash=hash*33+dir[i];
    for(int i=0;i<8;i++) hash=hash*33+name[i];
    return hash;
}

/* Only the file worker searches the card. A complete miss is different
 * from an I/O error: don't re-scan the entire index for an old photo. */
extern s32 file_seek(u32 *,u32,u32 *);
#if LUT_TNCS == 59
static volatile u32 read_failed;
#endif
u32 disk_key(u32 id,const char *index) {
    u32 key=0,f[4]={0},res[2];
#ifdef SHARE_END
    /* Playback lookup, thumbnail decode and transfer run serially on
     * the file task. The separate published selection is never touched. */
    u32 *buf=(u32 *)SHARE_BLOCK;
    enum { BLOCK=4096 };
    _Static_assert(BLOCK<=SHARE_BYTES,"LUT index scratch");
#else
    u32 buf[32];
    enum { BLOCK=sizeof(buf) };
#endif
    int failed=file_open(f,index,0);
    if(!failed) {
        u32 end=file_size(f)&~7u;
        while(end && end<=131072 && !key) {
            u32 len=end>BLOCK?BLOCK:end;
            end-=len;f[1]=end;f[2]=0;f[3]=0;
            failed=file_seek(f,0,res) || file_read(f,buf,len) || f[3]!=len;
            if(failed) break;
            for(int i=len/4-2;i>=0;i-=2) if(buf[i]==id) {key=buf[i+1];break;}
        }
        file_close(f);
        if(end>131072) failed=1;
    }
#if LUT_TNCS == 59
    read_failed=failed;
#endif
    return key;
}

#if LUT_TNCS == 59
/* v149 queues an index/count token but its JPEG reader uses the current
 * browser position. Never let an obsolete job label a different image. */
#define PB_CACHED MEM32(0x416d6bbcu)
#define PB_QUEUED MEM32(0x416d6bc0u)
static u32 current_photo(void) {
    return (MEM32(0xc144b938u)+1) | (MEM32(0xc144b93cu)<<16);
}
static void playback_fetch(u32 *arg) {
    static u32 retried;
    u32 token=*arg;
    if(token==current_photo()) {
        read_failed=0;
        ((void (*)(u32 *))0x15f0058u)(arg);
        if(token==current_photo()) {
            /* Retry once on the next browser poll. A short JPEG read also
             * reports zero; ordinary standard JPEGs have four valid bytes. */
            if(!read_failed || retried==token) {
                if(!read_failed) retried=0;
                return;
            }
            retried=token;
        }
        if(PB_CACHED==token) PB_CACHED=0;
    }
    if(PB_QUEUED==token) PB_QUEUED=0;
}
void playback_queue(void (*unused)(u32 *),const u32 *arg,u32 size) {
    (void)unused;
    if(file_job(playback_fetch,arg,size) && PB_QUEUED==*arg) PB_QUEUED=0;
}
u32 playback_native(u32 mode,u32 bytes) {
    if(!mode && bytes!=4) read_failed=1;
    return ((u32 (*)(u32))0x15e0e70u)(mode);
}
#endif
