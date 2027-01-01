/* One orientation per full-view job, including subsequent zoom/pan requests.
 * Never rewrite the capture orientation, the EXIF cache or the photo itself. */
#define PLAY_ROTATE_FLAG 0xc14c7d77u
static volatile u8 play_no_rotate,play_keep;
/* The file task reuses one decoder buffer for MPF previews and main JPEGs. */
#define PLAY_FILE MEM32(0xc14093c4u)
#define PLAY_DIMS MEM32(0xc1403e94u)
static u32 play_main_size,play_main_index;

static void play_begin(u32 index) {
    play_main_size=0;
    play_keep=portrait_on && !MEM8(0xc150b2bcu);
    play_no_rotate=MEM8(PLAY_ROTATE_FLAG);
    ((void (*)(u32))0x7ced8u)(index);
}

static u32 play_exif(u32 index) {
    u32 file=((u32 (*)(u32))0x1a5b0u)(index);
    /* Keep the camera's original sensor axes on the LCD. Do not depend on
     * a live orientation reading, which can be stale during playback. */
    return !index && play_keep && (file==6 || file==8) ? 1 : file;
}
static u32 play_current(void) {return play_exif(0);}
static u32 play_turn(void) {return ((u32 (*)(u32))0x30ab0u)(play_current());}

static u32 play_post(u32 cb,const u32 *reply,u32 bytes) {
    return ((u32 (*)(u32,const u32 *,u32))0x254e8u)(cb,reply,bytes);
}
static u32 play_zoom_done(u32 cb,const u32 *reply,u32 bytes) {
    play_main_index=PLAY_FILE;
    play_main_size=reply[0]==1 ? PLAY_DIMS : 0;
    /* Only a restarted touch job uses the follow-up callback at zoom start.
     * It expects {status,center,scale}, not the four-word start response. */
    if(cb==0x18090cu) {
        u32 out[3]={reply[0],0,0};
        if(reply[0]==1) {out[1]=reply[2];out[2]=reply[3]&65535;}
        return play_post(cb,out,sizeof(out));
    }
    return play_post(cb,reply,bytes);
}
static void play_continue(const u32 *arg,u32 worker) {
    if(!arg)return;
    u32 index=PLAY_FILE,cb=arg[0];
    if(cb!=0x18090cu || album_native) {
        ((void (*)(const u32 *))worker)(arg);return;
    }
    u32 ratio=worker==0x7b564u ? arg[1]&65535 : ALBUM_ZOOM;
    if(PAGE_NOW==ALBUM_PAGE && index==ALBUM_INDEX && index<ALBUM_COUNT &&
       (MEM32(0xc144b940u)==0 || MEM32(0xc144b940u)==3) && ratio>=100 && ratio<=1000) {
        if(play_main_size && play_main_index==index && play_main_size==PLAY_DIMS) {
            ((void (*)(const u32 *))worker)(arg);return;
        }
        if(ratio>100 && ALBUM_ZOOM>100) {
            /* A fit job replaced the main image. Rebuild on this same file
             * task, never rescale a preview using the main image's stride. */
            u32 start[8]={cb,index,0,0,0x01e002d0u,0,ratio,0};
            ((void (*)(const u32 *))0x7b2dcu)(start);return;
        }
    }
    /* Let the native GUI clear its pending bit even on a stale gesture. */
    const u32 failed[3]={6,0,0};
    play_post(cb,failed,sizeof(failed));
}
static void play_resize(const u32 *arg) {play_continue(arg,0x7b564u);}
static void play_pan(const u32 *arg) {play_continue(arg,0x7b6a4u);}

static void play_install(void) {
    /* The shared EXIF helpers are used by other pages too. Change only
     * still-view callers, in one transaction, including both zoom axes. */
    static const struct {u32 from,to;u16 offset[13];} hooks[]={
        {0x7ced8,(u32)play_begin,{0x978c,0xa184,0xb820,0xbfa8}},
        {0x254e8,(u32)play_zoom_done,{0xb53c}},
        {0x1a5b0,(u32)play_exif,{0x95d4,0x95e8,0x95fc,0x9858,0x986c,0x9f4c,
                                0xb414,0xb4cc,0xb8d0,0xbc08}},
        {0x789b8,(u32)play_current,{0x9e10,0x9e1c,0x9f18,0xb420,0xb63c,0xb648,
                                    0xb8dc,0xba5c,0xba68,0xbcd0}},
        {0x6b314,(u32)play_turn,{0x8c20,0x99e8,0xa2a4,0xa2b0}},
        {0x7bf94,(u32)play_turn,{0x8ddc,0x8dec,0xbcc4,0xbe14,0xbe24}},
        {PLAY_ROTATE_FLAG,(u32)&play_no_rotate,{0x98c4,0xa994,0xb76c}}
    };
    if(MEM32(VIEW+0x7b760u)!=0x7b2dcu || MEM32(VIEW+0x7b764u)!=0x7b564u ||
       MEM32(VIEW+0x7bf70u)!=0x7b6a4u || MEM32(VIEW+0x17de20u)!=0xe92d44f0u ||
       MEM32(VIEW+0x183080u)!=0xe92d4070u || MEM32(VIEW+0x7cedcu)!=0xe5810000u)return;
    play_no_rotate=MEM8(PLAY_ROTATE_FLAG);
    for(int apply=0;apply<2;apply++) {
        for(unsigned i=0;i<sizeof(hooks)/sizeof(*hooks);i++) {
            u32 src=hooks[i].from,dst=hooks[i].to;
            for(unsigned j=0;hooks[i].offset[j];j++) {
                u32 pc=0x70000u+hooks[i].offset[j];
                u32 old=src==PLAY_ROTATE_FLAG?src:encode_branch(BL_OP,pc,src);
                if(MEM32(VIEW+pc)!=old)return;
                if(apply)patch_word(pc,old,src==PLAY_ROTATE_FLAG?dst:encode_branch(BL_OP,pc,dst));
            }
        }
    }
    patch_word(0x7b764u,0x7b564u,(u32)play_resize);
    patch_word(0x7bf70u,0x7b6a4u,(u32)play_pan);
    /* Both pan paths clamp the bottom to height-1 but start at height-span.
     * Use the same last row (r1) for both ends. Otherwise the scaler loses
     * a source row and can leave LCD row 479 untouched at the lower edge. */
    if(MEM32(VIEW+0x7a7b8u)==0xe2471001u && MEM32(VIEW+0x7a7c4u)==0xe047b005u &&
       MEM32(VIEW+0x7aea8u)==0xe24b1001u && MEM32(VIEW+0x7aeb4u)==0xe04ba005u) {
        patch_word(0x7a7c4u,0xe047b005u,0xe041b005u);
        patch_word(0x7aeb4u,0xe04ba005u,0xe041a005u);
    }
    play_ready=1;
}
