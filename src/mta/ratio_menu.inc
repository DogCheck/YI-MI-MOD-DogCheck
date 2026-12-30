/* Part of the existing 0B00 renderer and touch dispatcher. */
#include "ratio.h"
static void request_redraw(void);
static int ext_read_touch_xy(const u32 *,int *,int *);
static u8 editing,custom_page,cursor,length,notice,ratio_down;
static char input[12];
static int ratio_page(void) {
    return AUTHOR_MENU_SUB==9 && AUTHOR_MENU_TAB==2 && MEM32(0x416d6b18u)==9;
}
static void ratio_reset(void) {editing=custom_page=cursor=length=notice=ratio_down=0;input[0]=0;}
/* Stretch the original digits for touch, or condense them for the HUD. */
static void digits(volatile u8 *p,int cx,int cy,const char *s,int step,u8 ink) {
    int n=0;while(n<11 && s[n])n++;
    int x=cx-n*step/2,h=step>=20?40:step>=15?30:18;
    for(int i=0;i<n;i++,x+=step) {
        const struct zh_glyph *g=find_glyph(s[i]);if(!g || !g->w || !g->h)continue;
        const u8 *bits=glyph_data(g->off);
        int w=(g->w*step+6)/13,hh=(h*g->h+7)/15,top=cy-hh/2;
        if(s[i]=='.')top=cy+h/2-hh;
        for(int y=0;y<hh;y++)for(int j=0;j<w;j++) {
            int k=y*g->h/hh*g->w+j*g->w/w;
            if(bits[k/8]&(1<<(k&7)))p[(top+y)*720+x+(step-w)/2+j]=ink;
        }
    }
}
void ratio_small(volatile u8 *p,const char *s) {
    int n=0;while(n<11 && s[n])n++;
    if(n)digits(p,428,15,s,n<=6?9:56/n,0xdb);
}
static void block(volatile u8 *p,int x,int y,int w,int h,u8 ink) {osd_fill_rows(p+720*y+x,w,h,ink);}
static void caption(volatile u8 *p,int cx,int y,const char *s,const u8 *color) {
    draw_utf8_on(p,cx-ext_measure_utf8(s)/2,y-13,s,color,720);
}
static const char keys[]="123<456>789:0.DK";
static void ratio_draw(volatile u8 *p) {
    if(!p)return;
    block(p,176,0,544,480,C_BG_RIGHT);block(p,176,0,544,60,C_HDR_BG);
    caption(p,292,30,editing?"<  添加比例":"<  画幅比例",k_ramp_white);
    if(editing) {
        caption(p,590,30,notice?"比例无效或已满":"宽 : 高",notice?k_ramp_amber:k_ramp_grey);
        block(p,186,66,524,68,0xdb);
        digits(p,448,100,input,32,0x16);
        block(p,446+32*cursor-16*length,75,3,50,0xde);
        for(int i=0;i<16;i++) {
            int x=176+136*(i%4),y=140+85*(i/4);
            block(p,x+3,y+3,130,79,i==15?0xea:C_HDR_BG);
            char s[]={keys[i],0};
            if(i>=14)caption(p,x+68,y+42,i==14?"删除":"确定",k_ramp_white);
            else digits(p,x+68,y+42,s,34,0xdb);
        }
    } else {
        caption(p,600,30,"+ 添加比例",k_ramp_amber);
        u32 current=ratio_active();
        for(u32 j=0;j<10;j++) {
            u32 i=j+custom_page*10;if(i>=ratio_count())break;
            int x=176+272*(j%2),y=60+72*(j/2);
            block(p,x+3,y+3,266,66,current==i?0xea:C_HDR_BG);
            char s[12];ratio_text(s,i);
            if(i<10)digits(p,x+136,y+36,s,24,0xdb);
            else {
                int n=0;while(s[n])n++;
                digits(p,x+98,y+36,s,n<=7?24:178/n,0xdb);
                caption(p,x+230,y+36,"删除",current==i?k_ramp_white:k_ramp_amber);
            }
        }
        caption(p,308,450,notice?"请检查照片格式":"预设",custom_page?k_ramp_grey:k_ramp_amber);
        caption(p,580,450,"自定义",custom_page?k_ramp_amber:k_ramp_grey);
    }
    block(p,176,60,6,8,0x97);
}
void ratio_menu_draw(const u32 *state,u32 flags,u32 full) {
    if(*state==9 && (flags&7)==2 && AUTHOR_OSD_PLANE==3 && AUTHOR_OSD_FB==(u32)menu_fb() && AUTHOR_OSD_FB) {
        ratio_draw((volatile u8 *)AUTHOR_OSD_FB);return;
    }
    ((void (*)(const u32 *,u32,u32))0x15ea059u)(state,flags,full);
}
static void key_press(char k) {
    if(k=='<'){if(cursor)cursor--;return;}
    if(k=='>'){if(cursor<length)cursor++;return;}
    if(k=='D') {
        if(cursor){cursor--;for(int j=cursor;j<length;j++)input[j]=input[j+1];length--;}
    } else if(k=='K') {
        int i=ratio_add(ratio_parse(input));if(i<0){notice=1;return;}
        editing=0;custom_page=i>=10;notice=!ratio_select(i);
    } else if(length<11) {
        for(int j=length+1;j>cursor;j--)input[j]=input[j-1];
        input[cursor++]=k;length++;
    }
}
static int ratio_touch(const u32 *msg) {
    u32 id=msg[2];
    if(editing && (id==0x10054 || id==0x10055)){ratio_reset();request_redraw();return 1;}
    if(id==0x200c1 || id==0x200c0)return 1;
    if(id-0x400d0u>=12)return 0;
    if(id==0x400d0) {
        int x,y;ratio_down=0;
        if(!ext_read_touch_xy(msg,&x,&y) || x<176 || x>=720 || (u32)y>=480 || (!editing && y<60 && x<448))return 0;
        g_down_x=x;g_down_y=y;ratio_down=1;return 1;
    }
    if(!ratio_down)return 0;
    if(id!=0x400d1){if(id>=0x400d6 || id==0x400d2)ratio_down=2;return 1;}
    int x=g_down_x,y=g_down_y,rx,ry,cancel=ratio_down==2;
    ratio_down=0;
    if(cancel || (ext_read_touch_xy(msg,&rx,&ry) && rx>0 && ry>0 && ((u32)(rx-x+54)>108 || (u32)(ry-y+40)>80)))return 1;
    notice=0;
    if(editing) {
        if(y<60)editing=0;
        else if(y>=140)key_press(keys[(y-140)/85*4+(x-176)/136]);
        else {int pos=(x-448+16*length+16)/32;cursor=pos<0?0:pos>length?length:pos;}
    } else if(y<60){editing=1;length=cursor=0;input[0]=0;}
    else if(y>=420)custom_page=x>=448;
    else {
        u32 i=custom_page*10+(y-60)/72*2+(x>=448);
        if(i<ratio_count()) {
            if(custom_page && (x-176)%272>=194)ratio_delete(i);
            else notice=!ratio_select(i);
        }
    }
    request_redraw();return 1;
}
