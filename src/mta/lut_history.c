/* V41 places these helpers next to the ISP adapter; older builds link them
 * with the HUD. The eight-byte on-card records are unchanged. */
#include "../module/mod.h"
#include "lut_profile.h"

volatile u32 pending[RECENT][2],head,tail;

u32 photo_id(const volatile u8 *dir,const volatile u8 *name) {
    u32 hash=5381;
    for(int i=0;i<8;i++) hash=hash*33+dir[i];
    for(int i=0;i<8;i++) hash=hash*33+name[i];
    return hash;
}

/* Playback can cache mode 40 before JPEG close, or after a flush. Read
 * the key twice: the producer invalidates it before reusing the slot. */
u32 recent_key(u32 id) {
    u32 h=head;
    for(u32 n=0;n<RECENT && h;n++) {
        u32 i=--h%RECENT,key=pending[i][1];
        if(pending[i][0]==id && key==pending[i][1]) return key;
    }
    return 0;
}
