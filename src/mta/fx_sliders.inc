/* v149 effects tab (4000). The original setup word still owns the enable
 * bits, including the restrictions for modes which cannot process JPEGs. */
#define FX_FILE "\\M1FX.BIN"
#define FX_SETUP() (((u32 (*)(void))0x15e6b8cu)())
#define FX_SHEET (PAGE_NOW==0x416d45acu && !MEM32(0x416d6ac4u) && !MENU_MOVING)
enum { FX_X=208, FX_SPAN=400, FX_TOP=62, FX_ROW=50 };
typedef union { u32 word; u8 v[4]; } fx_value; /* grain, radius index, halo, tag */
static volatile fx_value fx_saved, fx_drag, fx_shots[16];
static volatile u32 fx_queued,fx_drawn;
static volatile u8 fx_row,fx_panel;

static fx_value fx_current(u32 setup) {
    fx_value f={.word=fx_saved.word};
    if(!f.word) { f.v[1]=6;f.v[3]=0x61; }
    if(!(setup&0x3000))f.v[0]=0;
    else if(!f.v[0])f.v[0]=(setup&0x2000)?100:53;
    if(!(setup&0x10000))f.v[2]=0;
    else if(!f.v[2])f.v[2]=100;
    return f;
}

static void fx_load(void) {
    u32 file[4]={0};fx_value pair[2];
    if(file_open(file,FX_FILE,0))return;
    if(file_size(file)==8 && !file_read(file,pair,8) && file[3]==8 &&
       pair[0].word==~pair[1].word && pair[0].v[3]==0x61 && pair[0].v[0]<=100 &&
       pair[0].v[1]<=6 && pair[0].v[2]<=100 && !fx_saved.word)fx_saved.word=pair[0].word;
    file_close(file);
}
static void fx_store(u32 *arg) {
    u32 pair[]={*arg,~*arg};
    if(*arg==fx_saved.word)whole_file(FX_FILE,pair,sizeof(pair));
}

/* Latch each exposure independently of both subsequent menu edits and the
 * preview task. The v149 stamp queue and this side table each have 16 slots. */
u32 fx_exposure(void) {
    u32 how=((u32 (*)(void))0x15e64c0u)();
    fx_shots[(how>>16)&15].word=fx_current(how<<4).word;
    return how;
}
void fx_strength(u32 *s,u32 how) {
    fx_value f={.word=fx_shots[(how>>16)&15].word};
    /* Keep 1% above the midtone quantizer while preserving a true off. */
    s[0]=f.v[0]?4+(176u*f.v[0]+50)/100:0;
    s[1]=f.v[1];
    s[3]=(560u*f.v[2]+50)/100;
    s[8]=(how>>2)&1;
}

static u8 fx_position(u32 row,int x) {
    int d=x<FX_X?0:x>FX_X+FX_SPAN?FX_SPAN:x-FX_X;
    return row==1?(d*6+200)/400:(d+2)/4;
}
/* Slow drags can be reduced to DOWN, swipe and UP by the gesture task.
 * Sample the panel only for a drag started on a track. The renderer and
 * tick never write to the GUI task's drag record. */
static fx_value fx_preview(void) {
    fx_value f={.word=fx_drag.word};
    if(f.word && fx_panel && MEM8(0xc1469c5au)==1) {
        u32 x=MEM16(0xc1469c4eu),row=fx_row;
        if(x<720 && MEM16(0xc1469c50u)<480)f.v[row]=fx_position(row,x);
    }
    return f;
}
static void fx_tracks(volatile u8 *fb,u32 setup) {
    fx_value f=fx_preview();
    if(!f.word)f=fx_current(setup);
    for(int i=0;i<3;i++) {
        u32 v=f.v[i];
        int y=FX_TOP+FX_ROW/2+i*FX_ROW;
        u32 w=i==1?(v*FX_SPAN+3)/6:v*4;
        volatile u8 *p=fb+y*720+FX_X;
        osd_fill_rows(p-18*720-14,506,36,0x16);
        osd_fill_rows(p-3*720,FX_SPAN,6,0x35);
        osd_fill_rows(p-3*720,w,6,0xe3);
        osd_fill_rows(p+w-9-13*720,18,26,0xdb);
        osd_fill_rows(p+w-12-10*720,24,20,0xdb);
        char buf[6],*end=share_number(buf,v);
        if(i!=1){*end++='%';*end=0;}
        draw_utf8_on(fb,696-ext_measure_utf8(buf),y-ZH_LINE_H/2,buf,k_ramp_amber,700);
    }
    fx_drawn=f.word;
}
void fx_draw(u32 setup) {
    volatile u8 *fb=(volatile u8 *)AUTHOR_OSD_FB;
    if(!valid_menu_plane((u32)fb))return;
    void (*label)(int,int,u32,u32)=(void *)0x15e8090u;
    void (*button)(int,int,int,int,u32,u32)=(void *)0x15e9634u;
    u32 grey=0x160d4d5u;
    label(24,87,0x3a,grey);
    draw_utf8_on(fb,24,137-ZH_LINE_H/2,"颗粒大小",(const u8 *)grey,FX_X-24);
    label(24,187,0x40,grey);
    fx_tracks(fb,setup);
    label(24,238,0x3b,grey);
    for(u32 i=0;i<3;i++)button(208+165*i,215,158,46,((const u16 *)0x160f89au)[i],((setup>>14)&3)==i);
    button(24,269,332,48,0x41,setup&0x20000);
    button(364,269,332,48,0x42,setup&0x40000);
    u32 why=((u32 (*)(void))0x15e63d4u)();
    ((void (*)(int,int,u32,u32))0x15e9b58u)(360,344,why?((const u16 *)0x160ecd6u)[why]:0x43,why?grey+3:grey);
}
static void fx_redraw(u32 mask) {
    fx_queued=0;
    if(!FX_SHEET)return;
    FW_OSD_FLUSH(1,mask);
    fx_tracks((volatile u8 *)0x43218000u,FX_SETUP());
    ((void (*)(u32,u32,u32))0x160105cu)(1,FX_TOP+FX_ROW/2-18,FX_TOP+5*FX_ROW/2+17);
    FW_OSD_FLUSH(0,mask);
}
static void fx_request(u32 now) {
    if(!queue_draw(&fx_queued,now))return;
    u32 q[3]={(u32)fx_redraw,1,0};
    osd_request(q);
}
static __attribute__((noinline)) void fx_tick(u32 t) {
    if(!fx_drag.word)return;
    if(!FX_SHEET) {fx_drag.word=0;return;}
    if(fx_preview().word!=fx_drawn)fx_request(t);
}
void fx_msg(const u32 *msg) {
    u32 id=msg[2]-0x400d0u;
    int x,y;
    if(!id || !FX_SHEET)fx_drag.word=0;
    if(!id && FX_SHEET && ext_read_touch_xy(msg,&x,&y) && x>=FX_X-24 && x<700 &&
       (unsigned)(y-FX_TOP)<3*FX_ROW) {
        fx_row=(y-FX_TOP)/FX_ROW;
        fx_panel=MEM8(0xc1469c5au)==1;
        fx_drag.word=fx_current(FX_SETUP()).word;
    }
    if(!fx_drag.word || id>=12) {
        ((void (*)(const u32 *))0x15f7fe5u)(msg);
        return;
    }
    if(id<=1 || id==3) {
        int valid=ext_read_touch_xy(msg,&x,&y);
        /* UP may carry the midpoint of the swipe. The previous hardware
         * sample contains the last real position after a one-finger lift. */
        if(id==1 && fx_panel && !MEM8(0xc1469c5au) && MEM16(0xc1469c58u)==1 &&
           MEM16(0xc1469c5eu)<720 && MEM16(0xc1469c60u)<480) {
            x=MEM16(0xc1469c5eu);y=MEM16(0xc1469c60u);valid=1;
        }
        if(valid && (u32)x<720 && (u32)y<480 && (x || y))fx_drag.v[fx_row]=fx_position(fx_row,x);
    } else return;
    if(id==1) {
        fx_value f={.word=fx_drag.word};
        fx_saved.word=f.word;fx_drag.word=0;
        u32 bits=(f.v[0]?(f.v[0]>75?0x2000:0x1000):0)|(f.v[2]?0x10000:0);
        if((FX_SETUP()&0x13000)!=bits)((void (*)(u32,u32))0x15e6b71u)(0x13000,bits);
        if(MEM32(0xc14010d0u)==1)file_job(fx_store,&f.word,4);
        ((fn_void_t)0x14b544u)();
    }
    fx_request(now_ms());
}
