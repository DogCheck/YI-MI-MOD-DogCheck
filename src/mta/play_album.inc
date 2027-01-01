/* Keep a single display owner: the stock viewer handles every touch,
 * frame swap, zoom/pan transform and index wraparound. */
#define ALBUM_PAGE 0xc09cc7f0u
#define ALBUM_INDEX MEM32(0xc144b938u)
#define ALBUM_COUNT MEM32(0xc144b93cu)
#define ALBUM_ZOOM MEM16(0xc144b78cu)
#define ALBUM_BUSY MEM32(0xc144b82cu)
static volatile u32 album_pending,album_time,album_posted;
static volatile u8 album_pinch,album_down,play_ready;
static u32 album_serial;

static int album_fit(void) {
    return PAGE_NOW==ALBUM_PAGE && !album_down && !album_pinch &&
           !MEM32(0xc144b94cu) && ALBUM_ZOOM<=100;
}
static int album_ready(void) {
    return !ALBUM_BUSY && !MEM32(0xc144b948u) && MEM32(0xc144b950u)==~0u;
}
static void album_cancel(void) {
    album_posted=album_pending=0;
}
static void album_reset_drag(void) {
    /* The native viewer drops UP while resizing. Don't carry a previous
     * finger's origin, pinch distance or motion type into the next drag. */
    MEM8(0xc144b794u)=0;
    MEM16(0xc144b796u)=MEM16(0xc144b798u)=0xffff;
    MEM16(0xc144b79au)=MEM16(0xc144b79cu)=0;
    MEM8(0xc15579c6u)=0;
}
static void album_touch(u32 id) {
    album_cancel();
    if(id==0x400d0) {
        album_down=1;album_pinch=0;
        if(!album_native && play_ready && ALBUM_ZOOM>100)album_reset_drag();
    }
    if(id==0x400da || id==0x400db)album_pinch=1;
    if(id==0x400d1 || id==0x400d2) {
        if(!album_native && play_ready && ALBUM_BUSY && (album_pinch || ALBUM_ZOOM>100))album_reset_drag();
        album_down=album_pinch=0;
    }
}
static void album_step(void) {
    u32 pending=album_pending;
    album_pending=0;
    if(pending)((void (*)(u32))0x183080u)(pending==1);
}
u32 album_wheel(u32 page,const u32 *msg) {
    if(!msg)return 0;
    u32 id=msg[2];
    if(id-0x400d0u<12 || id-0x10000u<0x20000u)album_cancel();
    if(!album_native && (album_pinch || album_down) && id==0x200c1)return 0;
    if(!album_native && album_pinch && id-0x400d6u<4)return 0;
    if(id==0x200c1 && !album_native && album_fit()) {
        const u32 *event=(const u32 *)msg[3];
        if(!event || event[0]!=id || !event[1] || ALBUM_COUNT<2)return 0;
        s32 delta=((s32 (*)(const u32 *))0x14b720u)(event);
        if(!delta)return 0;
        album_time=now_ms();
        album_pending=delta>0?1:2;
        if(album_ready())album_step();
        return 0;
    }
    return ((u32 (*)(u32,const u32 *))0x184ae4u)(page,msg);
}

/* Only a deferred wheel step can post a reload. A touch cancels its ticket. */
static void album_resume(u32 *arg) {
    if(*arg!=album_posted)return;
    if(!album_native && album_fit() && album_ready() && ALBUM_COUNT>1 && now_ms()-album_time<400)
        album_step();
    album_cancel();
}
static void album_tick(u32 now) {
    if(PAGE_NOW!=ALBUM_PAGE) {
        album_cancel();album_down=album_pinch=0;
        return;
    }
    if(play_ready && MEM32(0xc09ccc04u)==0x184ae4u && MEM32(0xc09ccc1cu)==0x185130u)
        MEM32(0xc09ccc04u)=(u32)album_wheel;
    if(!album_pending)return;
    if(album_native || !album_fit() || (s32)(now-album_time)>=400) {album_cancel();return;}
    if(album_posted || !album_ready())return;
    /* The GUI queue copies one word. A delayed job must not consume a
     * later gesture, even after returning to the same photo. */
    u32 ticket=album_serial+=2;
    ticket|=1;
    album_posted=ticket;
    if(((s32 (*)(void (*)(u32 *),u32 *,u32))0x254e8u)(album_resume,&ticket,4))album_cancel();
}
