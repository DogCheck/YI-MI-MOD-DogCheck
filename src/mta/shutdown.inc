/* Only the shutdown thunk calls this path. The first-boot page also uses
 * 148ef8, so neither its picture primitive nor the YI resource is patched.
 * v149 has copied its tables to 416b0000 before ext_wait_worker runs. The
 * old Live audio DMA area is free after build_32plus_mta relocates it. */
#define OFF_DATA 0x41612200u
#define OFF_SIZE 65536u
#define OFF_LINE (OFF_DATA+OFF_SIZE)
#define OFF_SCREEN 0x43218000u
_Static_assert(OFF_LINE+720<=SHARE_BLOCK && OFF_LINE+720<=0x416225dcu,"Shutdown memory overlap");
enum { OFF_FRAMES=12, OFF_DURATION=1500 };
static u32 off_bytes;
static volatile u32 off_pending;

static int off_scale(u32 s) {
    return s==1 || s==2 || s==3 || s==4 || s==5 || s==6 || s==8 || s==10 || s==12;
}
static u32 off_short(const u8 *p) {return p[0]|((u32)p[1]<<8);}

/* M1O1: CRC of bytes 8..end, integer scale, count, two zeroes, then
 * {u16 payload bytes, u16 dwell ms, row RLE}. A packet never spans rows.
 * Do the exact same bounds checks on preflight and on the screen task. */
static u32 off_frame(u32 pos,u32 end,u32 scale,u32 rows) {
    if(pos+4>end || end>OFF_SIZE || !off_scale(scale))return 0;
    const u8 *p=(const u8 *)(OFF_DATA+pos);
    u32 n=off_short(p);
    if(n>end-pos-4)return 0;
    p+=4;
    const u8 *last=p+n;
    for(u32 y=0;y<480;y+=scale) {
        u32 x=0;
        while(x<720) {
            if(p==last)return 0;
            u32 tag=*p++,count=(tag&127)+1,used=tag&128?1:count;
            if((u32)(last-p)<used || x+count*scale>720)return 0;
            if(y<rows) {
                u8 *q=(u8 *)(OFF_LINE+x);
                if(tag&128)mta_memset(q,*p,count*scale);
                else for(u32 i=0;i<count;i++) {
                    for(u32 j=0;j<scale;j++)*q++=p[i];
                }
            }
            p+=used;x+=count*scale;
        }
        for(u32 i=y;i<rows && i<y+scale;i++) {
            volatile u32 *dst=(volatile u32 *)(OFF_SCREEN+i*720);
            const u32 *src=(const u32 *)OFF_LINE;
            for(u32 j=0;j<180;j++)dst[j]=src[j];
        }
    }
    return p==last?pos+4+n:0;
}

static void shutdown_load(void) {
    off_bytes=0;
    u32 n=user_read("\\M1OFF.BIN",(void *)OFF_DATA,16,OFF_SIZE);
    const u8 *p=(const u8 *)OFF_DATA;
    if(!n || MEM32(OFF_DATA)!=0x314f314du || MEM16(OFF_DATA+10) ||
       !p[9] || p[9]>OFF_FRAMES ||
       mta_crc32_final(mta_crc32_update(~0u,p+8,n-8))!=MEM32(OFF_DATA+4))return;
    u32 pos=12,total=0;
    for(u32 i=0;i<p[9];i++) {
        u32 next=off_frame(pos,n,p[8],0);
        if(!next)return;
        u32 ms=off_short(p+pos+2);
        if(ms<80 || (total+=ms)>OFF_DURATION)return;
        pos=next;
    }
    if(n-pos>3)return;
    while(pos<n)if(p[pos++])return;
    off_bytes=n;
}

static int off_lcd(void) {
    return !MEM8(0xc150b2bcu) && MEM32(0xc09d0628u)==720 && MEM32(0xc09d062cu)==480 &&
        MEM32(0xc09bd444u)==0x04030201u && MEM8(0xc09b2c40u)<4 && plane_word(1)==0xc86000u;
}
static void shutdown_first(void) {
    off_pending=0;
    if(!off_bytes || !off_lcd()) {((fn_void_t)0x148ef8u)();return;}
    /* Same OSD transaction as 148ef8, replacing only the full-frame art.
     * v149 draws the card status afterwards, before its normal commit. */
    osd_begin();
    if(MEM8(0xc09c1c56u)) {
        ((void (*)(u32))0x14d74cu)(0xe5);
        ((fn_osd_show_t)0x14d81cu)(0,0xe5);
    } else {
        FW_OSD_PLANE_SHOW(1,0xe1);FW_OSD_PLANE_SHOW(2,0xe5);
        FW_OSD_PLANE_SHOW(3,0xe5);FW_OSD_PLANE_SHOW(4,0xe1);
    }
    u32 next=off_frame(12,off_bytes,MEM8(OFF_DATA+8),480);
    ((fn_void_t)0x129390u)();
    osd_end();
    if(!next) {((fn_void_t)0x148ef8u)();return;}
    MEM32(0xc1417dc8u)|=1;
    off_pending=next;
}

/* Event 80: the first commit released the OSD lock. Spend only the
 * existing wait, never block on another screen writer or read the SD. */
static s32 shutdown_wait(u32 ms) {
    u32 pos=off_pending;
    off_pending=0;
    if(!pos || ms<80)return dly_tsk(ms);
    const u8 *p=(const u8 *)OFF_DATA;
    u32 start=now_ms(),due=off_short(p+14),count=p[9];
    for(u32 i=1;i<count && i<OFF_FRAMES;i++) {
        if(due<80 || due>=OFF_DURATION || due+40>=ms || pos+4>off_bytes)break;
        u32 elapsed=now_ms()-start;
        if(elapsed<due) {
            s32 rc=dly_tsk(due-elapsed);
            if(rc)return rc;
            elapsed=now_ms()-start;
            if(elapsed<due)return dly_tsk(ms-due);
        }
        if(elapsed>=ms-40)break;
        u32 lock=MEM32(0xc140e558u);
        if(sem_take(lock,1,0))break;
        u32 delay=off_short(p+pos+2);
        if(delay>=80 && due+delay<=OFF_DURATION && off_lcd()) {
            u32 rows=MEM32(0x416d6b0cu)?384:480;
            pos=off_frame(pos,off_bytes,p[8],rows);
            /* plane_word(1) above marks rows 0..479 dirty for v149. Use
             * the same commit as 5a4c0, not the padded stock DMA length. */
            if(pos)((void (*)(u32))0x15db234u)(1);
        } else pos=0;
        sem_give(lock,1);
        if(!pos)break;
        due+=delay;
    }
    u32 elapsed=now_ms()-start;
    return elapsed<ms?dly_tsk(ms-elapsed):0;
}

static void shutdown_install(void) {
    if(!off_bytes || MEM32(VIEW+0x25c08u)!=0x15f869du ||
       MEM32(VIEW+0x1272dcu)!=0xea008705u || MEM32(VIEW+0x28970u)!=0xcb00c6c3u ||
       MEM32(VIEW+0x28990u)!=0xeb05b795u || MEM32(VIEW+0x5a4c0u)!=0xeb56035bu ||
       MEM32(VIEW+0x51e28u)!=encode_branch(B_OP,0x51e28u,0x15db25cu))return;
    patch_br(0x28990u,0xeb05b795u,BL_OP,(u32)shutdown_wait);
    patch_br(0x1272dcu,0xea008705u,B_OP,(u32)shutdown_first);
}
