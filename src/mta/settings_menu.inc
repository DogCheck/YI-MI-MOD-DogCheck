/* Four lists in tab 5 of v149's 0B00 menu. Keep 0x32 as the native parent
 * for language, clock, reset and version, but navigate to it vertically. */
#include "settings_font.h"
#define MENU_DIR MEM32(0x416d6b14u)
#define MENU_SUB MEM32(0x416d6b18u)
#define MENU_TAB MEM32(0x416d6b1cu)
#define MENU_MOVING (MEM32(0x416d6e5cu)>1u)
#define MENU_MARK 0xc6u
/* The 0x30 list has no entry callbacks. Only repurpose it in tab 5. */
#define SUB_BACKUP 0x30u
#define SUB_MEDIA 0x33u
#define SUB_VERSION 0x47u
#include "settings_backup.inc"

static int settings_list(u32 tab,u32 sub) {
    return tab==5 && (sub==0 || sub==SUB_BASIC_SETTINGS || sub==SUB_BACKUP || sub==SUB_MEDIA);
}
static int track_y(u32 sub) {return !sub?60:sub==SUB_BASIC_SETTINGS?180:sub==SUB_BACKUP?300:420;}
static u32 adjacent(u32 sub,int forward) {
    if(sub==SUB_BASIC_SETTINGS)return forward?SUB_BACKUP:0;
    if(sub==SUB_BACKUP)return forward?SUB_MEDIA:SUB_BASIC_SETTINGS;
    if(sub==SUB_MEDIA)return forward?SUB_MEDIA:SUB_BACKUP;
    return SUB_BASIC_SETTINGS;
}

u32 settings_dirs(void) {
    if(!MENU_DIR && settings_list(MENU_TAB,MENU_SUB))
        return g_panel_open ? 0 : MENU_SUB==SUB_MEDIA ? 2 : 3;
    return ((fn_u32_void_t)0x15f09b0u)();
}

/* The two halves of the AAPCS return value are tab (r0) and sub (r1).
 * v149 retains ownership of both staging planes, easing and snap-back. */
unsigned long long settings_scroll(u32 dir) {
    u32 tab=MENU_TAB,sub=MENU_SUB;
    if(settings_list(tab,sub) && (dir==1 || (dir==2 && sub)))
        sub=adjacent(sub,dir==1);
    else tab+=dir==1 ? 1u : -1u;
    return tab|((unsigned long long)sub<<32);
}

u32 settings_transition(u32 dir) {
    u32 old=MEM32(0x416d4550u);
    if(settings_list(MEM32(0x416d4554u),old) && settings_list(MENU_TAB,MENU_SUB) && old!=MENU_SUB)
        MENU_DIR=dir=track_y(old)<track_y(MENU_SUB)?1:2;
    return ((u32 (*)(u32))0x15fe918u)(dir);
}

enum { SETTINGS_ROWS=7, MEDIA_ROWS=1 };
static int settings_y(int row) {return (row*SCREEN_H+SCREEN_H/2)/SETTINGS_ROWS;}
static int settings_row(int y) {return y*SETTINGS_ROWS/SCREEN_H;}
static int settings_top(int row) {return (row*SCREEN_H+SETTINGS_ROWS-1)/SETTINGS_ROWS;}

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
        if(x>=ENTRY_RIGHT || y>=SCREEN_H || MENU_SUB==SUB_BACKUP || MENU_SUB==SUB_MEDIA)return 0;
        int row=MENU_SUB ? settings_row(y) : y/80;
        return row<(MENU_SUB ? 4 : 5) ? 11+row : 0;
    }
    return ((u32 (*)(u32))0x15f6be5u)(xy);
}

/* Use the full strip between the UI switch and the module footer. */
enum { UPDATE_Y=HDR_H+3*ROW_H, UPDATE_H=396-UPDATE_Y };

/* v149 uses the same numbered boxes for hit testing and press feedback.
 * Box 1 remains the original UI switch; 0 ends the enumeration. */
u32 version_hit(const u32 *state,u32 row,u32 *box) {
    if(row!=2)return ((u32 (*)(const u32 *,u32,u32 *))0x15ec761u)(state,row,box);
    box[0]=TEXT_X;box[1]=UPDATE_Y;box[2]=ENTRY_DIV_W;box[3]=UPDATE_H;
    return 2;
}

void version_tap(u32 row) {
    if(row==1)((void (*)(u32))0x15ec781u)(row);
    else if(row==2 && MENU_SUB==SUB_VERSION && AUTHOR_MENU_SUB==SUB_VERSION)
        AUTHOR_PAGE_SWITCH(0xc09bbf58u,0x2800u); /* Same destination as PLAY+Q. */
}

static void settings_text(int index,int left,int cy,const u8 *ramp,volatile u8 *fb) {
    for(int i=0;settings_codes[index][i];i++) {
        unsigned off=settings_offsets[settings_codes[index][i]-1];
        const u8 *data=off<SETTINGS_SPLIT?settings_pixels+off:settings_extra+(off-SETTINGS_SPLIT);
        /* Stream the 24x24 glyph. Interpolate each source row once, keeping
         * the same zero padding and a single final rounding step. */
        u8 rows[2][30]={{0}},px[26]={0};
        u32 bits=0,available=0;
        int prev=-1;
        for(int y=0;y<30;y++) {
            volatile u8 *out=fb+(cy-15+y)*720+left+(125*i+2)/4;
            int sy=(8*y+9)/10,b=(8*y+9)%10;
            u8 *top=rows[1-(sy&1)],*low=rows[sy&1];
            if(sy!=prev) {
                prev=sy;
                if(sy==24) mta_memset(low,0,30);
                else {
                    for(int j=1;j<=24;j+=4) {
                        /* Same LSB-first code as build_settings_font(). */
                        while(available<11) {bits|=(u32)*data++<<available;available+=8;}
                        u32 v=0,n=1;
                        if(bits&1) {
                            if(!(bits&2)) {v=settings_common[(bits>>2)&15];n=6;}
                            else if(!(bits&4)) {v=settings_common[16+((bits>>3)&15)];n=7;}
                            else {v=bits>>3;n=11;}
                        }
                        bits>>=n;available-=n;
                        for(int k=0;k<4;k++,v>>=2)px[j+k]=v&3;
                    }
                    for(int x=0;x<30;x++) {
                        int sx=(8*x+9)/10,a=(8*x+9)%10;
                        low[x]=px[sx]*(10-a)+px[sx+1]*a;
                    }
                }
            }
            for(int x=0;x<30;x++) {
                int ink=(top[x]*(10-b)+low[x]*b+50)/100;
                if(ink)out[x]=ramp[ink-1];
            }
        }
    }
}

static void settings_label(int index,int cy) {
    settings_text(index,TEXT_X,cy,k_ramp_white,g_draw_fb);
}

static void version_button(void) {
    static const u8 inset[]={10,8,6,5,4,3,2,2,1,1};
    static const u8 dark[]={0xcb,0x8e,0x14};
    const int radius=sizeof(inset);
    ext_fill_rect(TEXT_X,UPDATE_Y+radius,ENTRY_DIV_W,UPDATE_H-2*radius,k_ramp_amber[2]);
    for(int y=0;y<radius;y++) {
        int dx=inset[y];
        ext_fill_rect(TEXT_X+dx,UPDATE_Y+y,ENTRY_DIV_W-2*dx,1,k_ramp_amber[2]);
        ext_fill_rect(TEXT_X+dx,UPDATE_Y+UPDATE_H-1-y,ENTRY_DIV_W-2*dx,1,k_ramp_amber[2]);
    }
    settings_text(7,TEXT_X+(ENTRY_DIV_W-124)/2,UPDATE_Y+UPDATE_H/2,dark,g_draw_fb);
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
    settings_thumb(track_y(sub));
    if(sub==SUB_BACKUP) {
        static const char *const status[]={"","保存中","读取中","已保存 M1SET.BIN","再次点击确认恢复",
            "再次点击确认恢复 BAK","恢复中","已恢复","部分设置未恢复","备份无效或读写失败","请插入存储卡"};
        settings_switch(movie_unlocked,settings_y(2));
        if(movie_available&MOVIE_LOW) {
            int cy=settings_y(3);
            const char *value=movie_flags&MOVIE_LOW?"低":"高";
            ext_fill_rect(565,cy-22,127,44,C_BG_RIGHT);
            ext_draw_utf8(684-ext_measure_utf8(value),cy-ZH_LINE_H/2,value,k_ramp_amber,694);
        }
        u32 state=backup_state;
        settings_switch(portrait_on,settings_y(4));
        settings_switch(electronic_shutter(),settings_y(5));
        settings_switch(external_video(),settings_y(6));
        for(int i=0;i<2;i++)ext_fill_rect(400,settings_y(i)-21,260,42,C_BG_RIGHT);
        if(state) {
            int cy=settings_y(backup_row);
            ext_draw_utf8(400,cy-ZH_LINE_H/2,status[state],k_ramp_amber,660);
        }
        backup_drawn=state;
    } else if(sub==SUB_BASIC_SETTINGS) {
        if(preview_ready)settings_switch(preview_on,settings_y(5));
        settings_switch(assist_on,settings_y(6));
    }
}

static void settings_rows(const u32 *state) {
    typedef void (*text_fn)(u32,int,int,const u8 *,int,int);
    text_fn text=(text_fn)0x15ea849u;
    if(!*state) {
        ext_fill_rect(178,400,518,80,C_BG_RIGHT);
        settings_label(0,440);settings_arrow(440);
    } else if(*state==SUB_BACKUP || *state==SUB_MEDIA) {
        ext_fill_rect(PANE_X,0,ENTRY_PANE_W,SCREEN_H,C_BG_RIGHT);
        static const u8 labels[SETTINGS_ROWS]={4,5,6,8,9,0,10};
        int media=*state==SUB_MEDIA,rows=media?MEDIA_ROWS:SETTINGS_ROWS;
        for(int i=0;i<rows;i++) {
            int cy=settings_y(i);
            if(i==5)text(0x8065,204,cy,k_ramp_white,0,400);
            else settings_label(media?11:labels[i],cy);
            if(i==3) {
                if(!(movie_available&MOVIE_LOW))ext_draw_utf8(644,cy-ZH_LINE_H/2,"--",k_ramp_grey,695);
            } else if(i<=1)settings_arrow(cy);
            if(i+1<rows)ext_fill_rect(204,settings_top(i+1)-2,492,2,C_DIV_SUB);
        }
    } else {
        static const u8 ids[]={0x90,0x8f,0x73,0x40};
        ext_fill_rect(PANE_X,0,ENTRY_PANE_W,SCREEN_H,C_BG_RIGHT);
        for(int i=0;i<SETTINGS_ROWS;i++) {
            int cy=settings_y(i);
            if(i<4)text(ids[i],204,cy,(state[9+i]&0x100)?k_ramp_white:k_ramp_grey,0,400);
            else settings_label(i-3,cy);
            if(i==4)text(sp_on?71:2,647,cy,k_ramp_amber,2,100);
            if(i<5)settings_arrow(cy);
            if(i<6)ext_fill_rect(204,settings_top(i+1)-2,492,2,C_DIV_SUB);
        }
    }
    settings_indicators(*state);
}

static int valid_menu_plane(u32 address) {
    return address>=0x431b3800u && address<=0x4340e800u && !((address-0x431b3800u)%0x64800u);
}
void settings_menu_draw(const u32 *state,u32 flags,u32 full) {
    u32 address=AUTHOR_OSD_FB;
    if(*state==9 && (flags&7)==2 && AUTHOR_OSD_PLANE==3 && address==(u32)menu_fb() && address) {
        ratio_draw((volatile u8 *)address);return;
    }
    int list=settings_list(flags&7,*state);
    if(!list || !*state)((void (*)(const u32 *,u32,u32))0x15ea059u)(state,flags,full);
    /* 5 and 6 are transition surfaces. Never write the text scratch plane. */
    if(!valid_menu_plane(address))return;
    volatile u8 *saved=g_draw_fb;
    g_draw_fb=(volatile u8 *)address;
    if(list) {
        if(g_panel_open && *state==AUTHOR_MENU_SUB && AUTHOR_OSD_PLANE==OSD_PLANE_MENU)
            draw_settings_pane();
        else settings_rows(state);
    } else {
        if(*state==SUB_VERSION && (flags&7)==5)version_button();
        for(int y=60;y<SCREEN_H;y+=120)
            if(g_draw_fb[y*720+705]==MENU_MARK) {settings_thumb(240);break;}
    }
    g_draw_fb=saved;
}
