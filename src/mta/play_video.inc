/* The file task owns the DCF tables. Extend the local playback scan only;
 * the next native scan must rebuild every count, even in last-folder mode. */
static u32 video_extra;
static u8 video_scan,video_active,video_recount;
enum { VIDEO_DIRS=900, VIDEO_FILES=9999, VIDEO_NAMES=20000 };

static u32 video_count(u32 mode) {
    video_scan=external_video() && mode<=1 && !((fn_u32_void_t)0x20d30u)();
    u32 result=((u32 (*)(u32))0xf36a8u)(video_scan?0:mode);
    video_scan=0;
    return result;
}
static u32 video_dirs(u32 *drive,u32 *state) {
    video_recount=video_active;
    video_active=video_extra=0;
    u32 rc=((u32 (*)(u32 *,u32 *))0xf32e4u)(drive,state);
    if(!video_scan || rc!=1 || drive[0]!=11 || (drive[12]&255)!=1 ||
       drive[8]!=drive[9] || drive[8]>drive[11] || drive[11]>VIDEO_DIRS)return rc;
    video_active=1;
    /* Prepend virtual DCIM and real, non-DCF children. Do not renumber
     * or append after the camera's last shooting directory. */
    uint16_t *index=(uint16_t *)0xc14c41ccu;
    uint16_t *extra=(uint16_t *)0x42ce2000u;
    u32 n=drive[8],k=0;
    if(n<VIDEO_DIRS)extra[k++]=0;
    for(u32 i=0;i<drive[11] && n+k<VIDEO_DIRS;i++) {
        const u8 *dir=(const u8 *)(0x42be1400u+i*16);
        if(dir[0]>' ' && dir[0]!='.' && !((u32 (*)(const u8 *))0xf220cu)(dir))extra[k++]=i;
    }
    for(u32 i=n;i;i--)index[i+k-1]=index[i-1];
    for(u32 i=0;i<k;i++)index[i]=extra[i];
    drive[8]=drive[9]=n+k;video_extra=k;
    return rc;
}
static u32 video_folders(u32 *drive,u32 *state,u32 mode) {
    return ((u32 (*)(u32 *,u32 *,u32))0xf3594u)(drive,state,video_recount?0:mode);
}
static u32 video_enter(u32 *drive,u32 *state,u32 idx) {
    int root=video_extra && !idx;
    if(video_extra && state[4]==0 && state[5]==5 && state[0]==0x4d494344u) {
        /* The root was presented as an album, not an actual child of DCIM. */
        state[5]=1;state[6]=0;
    }
    u32 rc=((u32 (*)(u32 *,u32 *,u32))0xf243cu)(drive,state,root?65535:idx);
    if(root && state[5]==1 && state[0]==0x4d494344u) {
        state[4]=0;state[5]=5;state[6]=1;
    }
    return rc;
}
static u32 video_list(u32 *out,u32 *cfg,u32 *drive) {
    u32 rc=((u32 (*)(u32 *,u32 *,u32 *))0xf26b0u)(out,cfg,drive);
    if(!video_active || rc!=1 || drive[0]!=11 || cfg[3]!=0x42b7f400u ||
       cfg[5]!=0xb38800u || MEM32(0xc09b0498u)!=0x42ce7000u ||
       out[2]>VIDEO_NAMES || out[1]>VIDEO_FILES || out[1]>out[2])return rc;
    /* Reuse the sorter's now dead byte map. Order indices (including zero)
     * refer to the original 20-byte short-name entries, never invented paths. */
    u8 *seen=(u8 *)0x42ce2000u;
    u32 *order=(u32 *)0x42ce7000u;
    u8 *kind=MEM32(0xc09b0cccu)?(u8 *)0xc2cfa880u:0;
    u32 n=MEM32(0xc14093ecu)<video_extra?0:out[1],add=0;
    mta_memset(seen,0,out[2]);
    for(u32 i=0;i<n;i++) {
        if(order[i]>=out[2])return rc;
        seen[order[i]]=1;
    }
    for(u32 i=0;i<out[2] && n+add<VIDEO_FILES;i++) {
        const u8 *p=(const u8 *)(cfg[3]+20*i);
        if(!seen[i] && p[0]>' ' && p[0]!='.' && !(p[11]&0x1e) &&
           ((u32 (*)(const u8 *))0xf0e00u)(p+8)==0x20) {seen[i]=2;add++;}
    }
    for(u32 i=n;add && i;i--) {
        order[i+add-1]=order[i-1];
        if(kind)kind[i+add-1]=kind[i-1];
    }
    for(u32 i=0,j=0;j<add && i<out[2];i++)if(seen[i]==2) {
        order[j]=i;
        if(kind)kind[j]=0;
        j++;
    }
    order[n+add]=0;out[1]=n+add;
    return rc;
}
static void video_install(void) {
    static const struct {u32 pc,old,dst;} site[]={
        {0x76480,0xf36a8,(u32)video_count},{0xf36f8,0xf32e4,(u32)video_dirs},
        {0xf378c,0xf3594,(u32)video_folders},{0xf2974,0xf26b0,(u32)video_list},
        {0xf362c,0xf243c,(u32)video_enter},{0xf369c,0xf243c,(u32)video_enter},
        {0xf2a08,0xf243c,(u32)video_enter}
    };
    for(u32 i=0;i<sizeof(site)/sizeof(*site);i++)
        if(MEM32(VIEW+site[i].pc)!=encode_branch(BL_OP,site[i].pc,site[i].old))return;
    for(u32 i=0;i<sizeof(site)/sizeof(*site);i++)
        patch_br(site[i].pc,encode_branch(BL_OP,site[i].pc,site[i].old),BL_OP,site[i].dst);
}
