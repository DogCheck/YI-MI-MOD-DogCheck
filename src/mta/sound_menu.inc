/* v149 copies 0x1610b8c..0x16325db once at boot. Its eight gamma
 * pointers are retired by tncs_adapter, leaving 0x416c1a50..0x416d1a4f.
 * No samples are published until the copy and all SD reads finish. */
#include "mta_crypto.h"
#define SHOT_WAV  0x416c1b00u
#define FOCUS_WAV 0x416c9600u
#define QUIET_WAV 0x416cd300u
#define AUDIO_PREF "\\M1USER.BIN"
enum { SHOT_MAX=31200, FOCUS_MAX=15360, QUIET_SIZE=1920 };
_Static_assert(SHOT_WAV>=0x416c1a50u && SHOT_WAV+44+SHOT_MAX<=FOCUS_WAV &&
    FOCUS_WAV+44+FOCUS_MAX<=QUIET_WAV && QUIET_WAV+44+QUIET_SIZE<=PICK_ADDR,"Sound overlap");

enum { SOUND_STOCK, SOUND_CARD, SOUND_MUTE };
static volatile u32 sound_options, sound_valid;
static volatile u8 options_error,options_drawn;
static int options_ok(u32 bits) {
    return bits<32 && (bits&3)<3 && (bits&12)<12;
}
static int user_read(const char *path,void *dest,u32 min,u32 max) {
    u32 f[4]={0};
    if(file_open(f,path,0))return 0;
    u32 n=file_size(f);
    int ok=n>=min && n<=max && !(n&3) && !file_read(f,dest,n) && f[3]==n;
    return !file_close(f) && ok?n:0;
}
static void options_store(u32 *arg) {
    u32 pair[]={0x61310000u|*arg,~(0x61310000u|*arg)};
    if(*arg==sound_options) {
        int ok=whole_file(AUDIO_PREF,pair,8)==1;
        if(*arg==sound_options)options_error=!ok;
    }
}
static void options_set(u32 bits) {
    sound_options=bits;
    options_error=MEM32(0xc14010d0u)!=1 || file_job(options_store,&bits,4)!=0;
}
static int external_video(void) {return (sound_options>>4)&1;}
static void wav_header(u32 a,u32 n) {
    /* The player only sees our canonical PCM header, never untrusted chunks. */
    static const u32 hdr[]={0x46464952,0,0x45564157,0x20746d66,16,0x10001,48000,96000,0x100002,0x61746164,0};
    mta_memcpy((void *)a,hdr,sizeof(hdr));
    MEM32(a+4)=n+36;MEM32(a+40)=n;
}
static int sound_sample(const char *path,u32 a,u32 limit) {
    int n=user_read(path,(void *)(a+36),8+QUIET_SIZE,8+limit)-8;
    if(n<0 || MEM32(a+36)!=0x31533159u ||
       mta_crc32_final(mta_crc32_update(~0u,(const u8 *)(a+44),n))!=MEM32(a+40))return 0;
    wav_header(a,n);return 1;
}
static void sound_load(void) {
    u32 pair[2];
    if(user_read(AUDIO_PREF,pair,8,8) && pair[0]==~pair[1] &&
       options_ok(pair[0]^0x61310000u))sound_options=pair[0]&31;
    wav_header(QUIET_WAV,QUIET_SIZE);
    mta_memset((void *)(QUIET_WAV+44),0,QUIET_SIZE);
    u32 valid=sound_sample("\\M1SHOT.BIN",SHOT_WAV,SHOT_MAX);
    valid|=sound_sample("\\M1FOCUS.BIN",FOCUS_WAV,FOCUS_MAX)<<1;
    __asm__ volatile("" ::: "memory");
    sound_valid=valid;
}
/* 1814c has already applied the original volume and enable checks.
 * Silence still completes the native playback task, including its callback. */
static u32 sound_dispatch(u32 *params) {
    u32 src=params[0],focus=src==0x61ceb0u;
    if(focus || src==0x6014d8u || src==0x6041e0u || src==0x610262u) {
        u32 mode=(sound_options>>(2*focus))&3;
        if(mode==SOUND_MUTE)params[0]=QUIET_WAV;
        else if(mode==SOUND_CARD && (sound_valid&(1u<<focus)))
            params[0]=focus?FOCUS_WAV:src==0x610262u?QUIET_WAV:SHOT_WAV;
    }
    return ((u32 (*)(u32 *))0x1000acu)(params);
}
static void sound_pane(void) {
    static const char *const modes[]={"原厂","自定义","静音"};
    ext_draw_utf8(TEXT_X,17,"<  自定义快门声",k_ramp_white,OPEN_RIGHT);
    for(int i=0;i<2;i++) {
        u32 mode=(sound_options>>(i*2))&3;
        draw_row(i*2,i?"对焦声音":"快门声音",modes[mode],k_ramp_amber);
        int ok=sound_valid&(1u<<i);
        draw_row(i*2+1,i?"M1FOCUS.BIN":"M1SHOT.BIN",ok?"已载入":mode==1?"未载入  使用原厂":"未载入",ok?k_ramp_white:k_ramp_grey);
    }
    options_drawn=options_error;
    draw_row(5,"< 返回",options_drawn?"设置未保存":0,k_ramp_amber);
}
