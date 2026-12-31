/* Two lists in tab 5 of v149's 0B00 menu. Keep 0x32 as the native parent
 * for language, clock, reset and version, but navigate to it vertically. */
#include "settings_font.h"
#define MENU_DIR MEM32(0x416d6b14u)
#define MENU_SUB MEM32(0x416d6b18u)
#define MENU_TAB MEM32(0x416d6b1cu)
#define MENU_MOVING (MEM32(0x416d6e5cu)>1u)
#define MENU_MARK 0xc6u

static int settings_list(u32 tab,u32 sub) {
    return tab==5 && (sub==0 || sub==SUB_BASIC_SETTINGS);
}

u32 settings_dirs(void) {
    if(!MENU_DIR && settings_list(MENU_TAB,MENU_SUB))
        return g_panel_open ? 0 : MENU_SUB ? 2 : 3;
    return ((fn_u32_void_t)0x15f09b0u)();
}

/* The two halves of the AAPCS return value are tab (r0) and sub (r1).
 * v149 retains ownership of both staging planes, easing and snap-back. */
unsigned long long settings_scroll(u32 dir) {
    u32 tab=MENU_TAB,sub=MENU_SUB;
    if(tab==5 && ((dir==1 && !sub) || (dir==2 && sub==SUB_BASIC_SETTINGS)))
        sub^=SUB_BASIC_SETTINGS;
    else tab+=dir==1 ? 1u : -1u;
    return tab|((unsigned long long)sub<<32);
}

u32 settings_transition(u32 dir) {
    u32 old=MEM32(0x416d4550u);
    if(MEM32(0x416d4554u)==5 && settings_list(MENU_TAB,MENU_SUB) && (old^MENU_SUB)==SUB_BASIC_SETTINGS)
        MENU_DIR=dir=old ? 2 : 1;
    return ((u32 (*)(u32))0x15fe918u)(dir);
}

static int settings_row(int y) {return y*7/SCREEN_H;}
static int settings_top(int row) {return (row*SCREEN_H+6)/7;}

/* Native press feedback normally includes the 60px sub-menu header. */
u32 settings_press(u32 hit) {
    u32 ink=((u32 (*)(u32))0x15f143du)(hit);
    if(AUTHOR_MENU_TAB==5 && AUTHOR_MENU_SUB==SUB_BASIC_SETTINGS && hit-11u<4u) {
        int top=settings_top(hit-11);
        MEM32(0x416d6d38u)=top;
        MEM32(0x416d6d40u)=settings_top(hit-10)-top;
    }
    return ink;
}

u32 settings_hit(u32 xy) {
    u32 x=xy&65535,y=xy>>16;
    if(x>=PANE_X && settings_list(MENU_TAB,MENU_SUB)) {
        if(x>=ENTRY_RIGHT || y>=SCREEN_H)return 0;
        int row=MENU_SUB ? settings_row(y) : y/80;
        return row<(MENU_SUB ? 4 : 5) ? 11+row : 0;
    }
    return ((u32 (*)(u32))0x15f6be5u)(xy);
}

static void settings_label(int index,int cy) {
    const u8 *src=settings_pixels+settings_offsets[index];
    int width=*src++,skip=0;
    for(int y=cy-15;y<cy+15;y++) {
        volatile u8 *out=g_draw_fb+y*720+TEXT_X;
        for(int i=0;i<width;i++,out+=4) {
            if(skip){skip--;continue;}
            int b=*src++;
            if((b&0xf0)==0xc0) {
                if(b!=0xc0){skip=b-0xc1;continue;}
                b=*src++;
            }
            for(int j=0;j<4;j++,b>>=2)if(b&3)out[j]=k_ramp_white[(b&3)-1];
        }
    }
}

static void settings_arrow(int cy) {
    for(int y=-10;y<=10;y++)ext_fill_rect(680-(y<0?-y:y),cy+y,4,1,MENU_MARK);
}

/* The native vertical blit ends at x=695. The track is outside that blit. */
static void settings_thumb(int cy) {
    ext_fill_rect(696,0,22,480,C_BG_RIGHT);
    ext_fill_rect(703,cy-34,6,68,MENU_MARK);
    ext_fill_rect(704,cy-35,4,70,MENU_MARK);
    ext_fill_rect(705,cy-36,2,72,MENU_MARK);
}

static void settings_indicators(u32 sub) {
    settings_thumb(sub ? 360 : 120);
    if(sub) {
        if(preview_ready)settings_switch(preview_on,377);
        settings_switch(assist_on,445);
    }
}

static void settings_rows(const u32 *state) {
    typedef void (*text_fn)(u32,int,int,const u8 *,int,int);
    text_fn text=(text_fn)0x15ea849u;
    if(!*state) {
        ext_fill_rect(178,400,518,80,C_BG_RIGHT);
        settings_label(0,440);settings_arrow(440);
    } else {
        static const u8 ids[]={0x90,0x8f,0x73,0x40};
        ext_fill_rect(PANE_X,0,ENTRY_PANE_W,SCREEN_H,C_BG_RIGHT);
        for(int i=0;i<7;i++) {
            int cy=(i*480+240)/7;
            if(i<4)text(ids[i],204,cy,(state[9+i]&0x100)?k_ramp_white:k_ramp_grey,0,400);
            else settings_label(i-3,cy);
            if(i==4)text(sp_on?71:2,647,cy,k_ramp_amber,2,100);
            if(i<5)settings_arrow(cy);
            if(i<6)ext_fill_rect(204,settings_top(i+1)-2,492,2,C_DIV_SUB);
        }
    }
    settings_indicators(*state);
}

void settings_menu_draw(const u32 *state,u32 flags,u32 full) {
    u32 address=AUTHOR_OSD_FB;
    if(*state==9 && (flags&7)==2 && AUTHOR_OSD_PLANE==3 && address==(u32)menu_fb() && address) {
        ratio_draw((volatile u8 *)address);return;
    }
    int list=settings_list(flags&7,*state);
    if(!list || !*state)((void (*)(const u32 *,u32,u32))0x15ea059u)(state,flags,full);
    /* 5 and 6 are transition surfaces. Never write the text scratch plane. */
    if(address<0x431b3800u || address>0x4340e800u || (address-0x431b3800u)%0x64800u)return;
    volatile u8 *saved=g_draw_fb;
    g_draw_fb=(volatile u8 *)address;
    if(list) {
        if(g_panel_open && *state==AUTHOR_MENU_SUB && AUTHOR_OSD_PLANE==OSD_PLANE_MENU)
            draw_settings_pane();
        else settings_rows(state);
    } else if(g_draw_fb[120*720+705]==MENU_MARK || g_draw_fb[360*720+705]==MENU_MARK)
        settings_thumb(240);
    g_draw_fb=saved;
}
