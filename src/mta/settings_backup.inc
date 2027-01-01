/* A versioned list of preferences, never a dump of USER, device IDs or
 * calibration. Card data cannot supply an address or a property number. */
#include "mta_crypto.h"
#define SET_FILE "\\M1SET.BIN"
#define SET_PREV "\\M1SET.BAK"
#define SET_MAGIC 0x3153314du
extern u32 get_prop(u32),album_native;
static volatile u32 portrait_on;
static volatile u32 movie_unlocked;
enum { MOVIE_LOW=1 };
static volatile u32 movie_flags, movie_available;
/* Quick grid cell 12 is item 24. Use v149's reader and masked setter,
 * including its default setup word and deferred preference commit. */
static u32 electronic_shutter(void) {
    return ((u32 (*)(u32))0x15ed875u)(24);
}
static void set_electronic_shutter(u32 on) {
    ((void (*)(u32,u32))0x15e6b71u)(1u<<21,on<<21);
}
/* Preserve the original profile's arguments, including the 64-bit space
 * request in r1:r2. ip=0 selects the stock encoder AND capacity path. */
static __attribute__((naked)) void movie_gate(void) {
    __asm__ volatile(
        "ldr ip, =movie_flags\n"
        "ldr ip, [ip]\n"
        "tst ip, #1\n"
        "movne ip, #0\n"
        "bxne lr\n"
        "ldr ip, =0xc14e11c4\n"
        "ldr pc, =0x927958\n"
        ".ltorg\n");
}
static void movie_limit(u32 limit) {
    if(limit!=1800 || !movie_unlocked)((void (*)(u32))0x13e170u)(limit);
}
static const struct preference {u8 id,max;} prefs[]={
    {0x26,1},{4,1},{0x7e,2},{0x7f,2},{0x7d,5},{0x7c,6},{0x80,6},{0x79,2},{0x6e,5},
    {0x66,11},{7,1},{0x2a,1},{0x2b,4},{0x2c,1},{1,2},{8,2},{2,7},{3,3},
    {6,5},{0x18,54},{0x21,7},{0x22,5},{5,9},{0x10,2},{0x19,1},{0x1e,2},{0x0a,1},{0x0e,3}
};
enum { N_PREFS=sizeof(prefs)/sizeof(*prefs), OMIT=255 };
struct snapshot {
    u32 magic;
    u8 value[N_PREFS],grid,peak,color,level,preview,lamp,hdmi,res,album,unlocked,live,date;
    u32 crc;
};
_Static_assert(sizeof(struct snapshot)==48,"bump backup version");
static struct snapshot backup;
enum { IDLE, SAVING, READING, SAVED, CONFIRM, PREVIOUS, APPLYING, RESTORED, PARTIAL, FAILED, NO_CARD };
static volatile u8 backup_state,backup_drawn,restore_queued,read_cancelled;
static u8 restore_pos,restore_partial,backup_row;
static u32 restore_time;

static int pref_valid(unsigned i,u32 v) {
    u32 id=prefs[i].id;
    if(v>prefs[i].max)return 0;
    if(id==0x79 || id==0x21 || id==0x22)return v!=0;
    if(id==0x7c)return !v || v>=3;
    if(id==0x66)return !v || v>=4;
    return id!=2 || (v!=1 && v!=4);
}
static u32 snapshot_crc(const struct snapshot *s) {
    return mta_crc32_final(mta_crc32_update(~0u,(const u8 *)s,sizeof(*s)-sizeof(s->crc)));
}
static int snapshot_ok(const struct snapshot *s) {
    if(s->magic!=SET_MAGIC || s->crc!=snapshot_crc(s))return 0;
    for(unsigned i=0;i<N_PREFS;i++)if(s->value[i]!=OMIT && !pref_valid(i,s->value[i]))return 0;
    return s->grid<=4 && s->color<5 && s->level<5 && s->res<=2 && s->unlocked<24 &&
        (s->album<=3 || ((s->album&128) && options_ok((s->album&127)>>2))) &&
        (s->peak|s->preview|s->lamp|s->hdmi|s->live|s->date)<=1;
}
static int read_snapshot(char *path,struct snapshot *s) {
    u32 f[4]={0};
    if(file_open(f,path,0))return 0;
    int ok=file_size(f)==sizeof(*s) && !file_read(f,s,sizeof(*s)) && f[3]==sizeof(*s);
    file_close(f);
    return ok && snapshot_ok(s);
}
static int write_snapshot(char *path,const struct snapshot *s) {
    struct snapshot verify;
    return whole_file(path,s,sizeof(*s))==1 && read_snapshot(path,&verify) && verify.crc==s->crc;
}
/* The file task alone owns the snapshot until it publishes a final state. */
static void settings_backup(u32 *op) {
    int result=FAILED;
    if(MEM32(0xc14010d0u)!=1)result=NO_CARD;
    else if(*op==SAVING) {
        struct snapshot old;
        if(snapshot_ok(&backup) && (!read_snapshot(SET_FILE,&old) || write_snapshot(SET_PREV,&old)) &&
           write_snapshot(SET_FILE,&backup))result=SAVED;
    } else if(read_snapshot(SET_FILE,&backup))result=CONFIRM;
    else if(read_snapshot(SET_PREV,&backup))result=PREVIOUS;
    __asm__ volatile("" ::: "memory");
    backup_state=(*op==READING && read_cancelled)?IDLE:result;
}
static int settings_busy(void) {
    return MEM8(0xc1401123u) || MEM32(0xc14098a0u) || MEM32(0xc15147c8u)-1<3;
}
static int backup_page(void) {
    return in_0b00_new_ui() && AUTHOR_MENU_TAB==5 && AUTHOR_MENU_SUB==SUB_BACKUP && !g_panel_open;
}
static int backup_busy(void) {
    return backup_state==SAVING || backup_state==READING || backup_state==APPLYING || restore_queued;
}
static void backup_tap(int row) {
    u32 state=backup_state;
    if(backup_busy())return;
    backup_state=IDLE;
    if(row>=2) {
        if(settings_busy())return;
        if(row==2)movie_unlocked=!movie_unlocked;
        else if(row==3)movie_flags^=movie_available&MOVIE_LOW;
        else if(row==4)portrait_on=!portrait_on;
        else if(row==5)set_electronic_shutter(!electronic_shutter());
        else if(row==6)options_set(sound_options^16);
        return;
    }
    backup_row=row;
    if(MEM32(0xc14010d0u)!=1) {backup_state=NO_CARD;return;}
    if(settings_busy()) {backup_state=FAILED;return;}
    if(row==1 && (state==CONFIRM || state==PREVIOUS)) {
        if(!snapshot_ok(&backup)) {backup_state=FAILED;return;}
        restore_pos=restore_partial=0;
        restore_time=now_ms();backup_state=APPLYING;return;
    }
    u32 op=row?READING:SAVING;
    if(!row) {
        backup.magic=SET_MAGIC;
        for(unsigned i=0;i<N_PREFS;i++) {
            u32 v=get_prop(prefs[i].id);
            backup.value[i]=pref_valid(i,v) && !(prefs[i].id==0x66 && v==4)?v:OMIT;
        }
        backup.grid=MEM32(0xc151493cu);
        backup.peak=sp_on;backup.color=sp_color;backup.level=sp_level;
        backup.preview=preview_on;backup.lamp=assist_on;backup.hdmi=dev_hdmi_live;
        /* Older snapshots have no marker: restore wheel/portrait only. */
        backup.res=hdmi_resolution;backup.album=128|(sound_options<<2)|album_native|(portrait_on<<1);
        /* Bits 3:4: 0 = legacy (leave alone), 1 = mechanical, 2 = electronic. */
        backup.unlocked=movie_unlocked|((movie_flags&MOVIE_LOW)<<1)|((1+electronic_shutter())<<3);
        backup.live=SWITCH!=LOFF;backup.date=DATE_WORD==DATE_ON;
        backup.crc=snapshot_crc(&backup);
    }
    read_cancelled=0;backup_state=op;
    if(file_job(settings_backup,&op,4))backup_state=FAILED;
}
/* 15DB34 belongs to the GUI task. Submit at most one changed preference
 * per round and check the page again after crossing the task boundary. */
static void restore_gui(u32 *arg) {
    (void)arg;
    if(backup_state!=APPLYING || !backup_page() || settings_busy() || MENU_MOVING) {
        backup_state=PARTIAL;
    } else {
        while(restore_pos<N_PREFS) {
            unsigned i=restore_pos++,id=prefs[i].id,v=backup.value[i];
            /* Keep older snapshots readable without reselecting a retired preset. */
            if(id==0x66 && v==4) {restore_partial=1;continue;}
            if(v==OMIT || v==get_prop(id) || (id==24 && get_prop(6)!=5))continue;
            if(!((u32 (*)(u32,u32))0x1597ecu)(id,v)) {restore_partial=1;continue;}
            ((void (*)(u32,u32,u32))0x15db34u)(id,v,0);
            if(get_prop(id)!=v)restore_partial=1;
            goto done;
        }
        /* Use v149's own LIVE/DATE handlers, including the clip worker and
         * per-item commit. Never write their flash words from this task. */
        while(restore_pos<N_PREFS+2) {
            u32 date=restore_pos++-N_PREFS;
            if(date ? backup.date==(DATE_WORD==DATE_ON) : backup.live==(SWITCH!=LOFF))continue;
            if(((u32 (*)(void))0x15e6a75u)() || !((u32 (*)(u32))0x15e0cb1u)(date))restore_partial=1;
            goto done;
        }
        u32 grid=backup.grid;
        if(grid!=MEM32(0xc151493cu)) {
            MEM32(0xc151493cu)=grid;
            ((void (*)(u32,u32,const u32 *))0x14ea88u)(8,1,&grid);
        }
        sp_on=backup.peak && sp_ready;sp_color=backup.color;sp_level=backup.level;
        preview_on=backup.preview && preview_ready;preview_delta=0;
        if(assist_on!=backup.lamp)assist_toggle();
        dev_hdmi_live=backup.hdmi;hdmi_resolution=backup.res;album_native=backup.album&1;
        portrait_on=(backup.album>>1)&1;
        if(backup.album&128) {
            u32 bits=(backup.album&127)>>2;
            if(bits!=sound_options)options_set(bits);
        }
        movie_unlocked=backup.unlocked&1;
        /* Bit 2 is reserved in older files. */
        u32 flags=(backup.unlocked>>1)&MOVIE_LOW,shutter=backup.unlocked>>3;
        movie_flags=flags&movie_available;
        if(movie_flags!=flags)restore_partial=1;
        if(shutter && shutter-1!=electronic_shutter())set_electronic_shutter(shutter-1);
        backup_state=restore_partial?PARTIAL:RESTORED;
    }
done:
    restore_time=now_ms();restore_queued=0;
}
static void backup_tick(u32 t) {
    u32 state=backup_state;
    if(!state || state==SAVING || restore_queued)return;
    if(state==READING) {if(!backup_page())read_cancelled=1;return;}
    if(!backup_page()) {backup_state=IDLE;return;}
    if(state==APPLYING && t-restore_time>=180) {
        u32 arg=0;
        restore_queued=1;
        if(((s32 (*)(void (*)(u32 *),u32 *,u32))0x254e8u)(restore_gui,&arg,4)) {
            backup_state=PARTIAL;restore_queued=0;
        }
    }
}
