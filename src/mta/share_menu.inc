/* Playback plane 1. Keep SD reads, JPEG decoding and radio work off the GUI. */
static void share_center(int x, int y, int w, const char *text, const u8 *color) {
    int dx=(w-ext_measure_utf8(text))/2;
    ext_draw_utf8(x+(dx>0 ? dx : 0),y,text,color,x+w);
}

static void share_button(int x,int y,int w,int h,const char *text,const u8 *color) {
    ext_fill_rect(x,y,w,h,C_HDR_BG);
    share_center(x,y+(h-ZH_LINE_H)/2,w,text,color);
}

static char *share_number(char *out, u32 n) {
    char rev[10]; int len=0;
    do { rev[len++]='0'+n%10; n/=10; } while (n);
    while (len) *out++=rev[--len];
    *out=0;
    return out;
}

static void share_count(int x,int y) {
    char buf[12];
    char *end=share_number(buf,PICK->count);
    *end++='/';
    share_number(end,SHARE_LIMIT);
    ext_draw_utf8(x,y,"已选",k_ramp_white,x+72);
    ext_draw_utf8(x+64,y,buf,k_ramp_amber,x+170);
}

static void share_tile(unsigned i,int x,int y) {
    static const u8 grey[]={0x57,0x2a,0x8c,0xae,0xc3,0xce,0xd5,0xdb};
    unsigned mark=share_mark(i);
    if (mark) ext_fill_rect(x-4,y-4,168,128,k_ramp_amber[2]);
    if (PICK->image[i]) {
        const u8 *src=PICK->pixels[i];
        for (int j=0;j<60;j++) {
            volatile u32 *row=(volatile u32 *)(g_draw_fb+(y+2*j)*SCREEN_W+x);
            for (int k=0;k<40;k+=4,src+=3) {
                u32 group=src[0]|src[1]<<8|src[2]<<16;
                for(int j=k;j<k+4;j++,group>>=6) {
                    u32 word=grey[group&7]*0x101u | grey[(group>>3)&7]*0x1010000u;
                    row[j]=row[j+SCREEN_W/4]=word;
                }
            }
        }
    } else {
        ext_fill_rect(x,y,160,120,C_HDR_BG);
        share_center(x,y+46,160,PICK->path[i][0] ? "JPG" : "---",k_ramp_grey);
    }
    if (!PICK->path[i][0]) return;
    char label[9];
    for (unsigned k=0;k<8;k++) {
        char c=PICK->path[i][15+k];
        label[k]=c=='.' ? 0 : c;
    }
    label[8]=0;
    share_center(x,y+125,160,label,mark ? k_ramp_amber : k_ramp_white);
    ext_fill_rect(x+122,y+4,34,32,mark ? 0x57 : C_HDR_BG);
    if (mark) {
        share_number(label,mark);
        share_center(x+122,y+6,34,label,k_ramp_amber);
    } else {
        ext_fill_rect(x+129,y+10,20,20,0xdb);
        ext_fill_rect(x+131,y+12,16,16,C_HDR_BG);
    }
}

static void share_draw(void) {
    char buf[24];
    u32 pages=(PICK->total+7)/8;
    char *end=share_number(buf,pages ? PICK->page+1 : 0);
    *end++='/';
    share_number(end,pages);
    u32 ready=PICK->published==PICK->epoch ? PICK->ready : 0;
    PICK->drawn=ready;
    ext_fill_rect(0,0,720,480,C_BG_RIGHT);
    ext_fill_rect(0,0,720,56,C_HDR_BG);
    ext_draw_utf8(18,14,"< 返回",k_ramp_white,142);
    share_count(282,14);
    ext_draw_utf8(620,14,"清空",PICK->count ? k_ramp_amber : k_ramp_grey,710);
    for (u32 i=0;i<SHARE_TILES && PICK->page*8+i<PICK->total;i++) {
        int x=16+176*(i%4), y=68+166*(i/4);
        if (i<ready) share_tile(i,x,y);
        else ext_fill_rect(x,y,160,120,C_DIV_SUB);
    }
    if (!pages) share_center(0,210,720,"无照片",k_ramp_grey);
    share_button(12,402,120,66,"<",PICK->page ? k_ramp_white : k_ramp_grey);
    share_center(132,421,200,buf,k_ramp_white);
    share_button(332,402,120,66,">",PICK->page+1<pages ? k_ramp_white : k_ramp_grey);
    share_button(464,402,244,66,"安卓互传",PICK->count ? k_ramp_amber : k_ramp_grey);
}

static void share_tap(int x,int y) {
    if ((u32)x>=720 || (u32)y>=480) return;
    if (y<60) {
        if (x<150) {
            PICK->epoch++;
            PICK->count=0;
            g_pb_mode=1;
            g_pb_mode_t0=now_ms();
        } else if (x>=570) PICK->count=0;
    } else if (y>=396) {
        if (x<144) share_page(-1);
        else if (x>=320 && x<458) share_page(1);
        else if (x>=464 && PICK->count) {
            PICK->epoch++;
            g_pb_mode=2;
            g_pb_mode_t0=now_ms();
            mta_start_scan();
        }
    } else if (x>=8 && x<712 && y<392) {
        unsigned slot=(y>=226 ? 4 : 0)+(x-8)/176;
        if (slot<PICK->drawn) share_toggle(slot);
    }
    request_pb_redraw();
}

static int pb_read_touch_xy(const u32 *,int *,int *);
static int share_gesture(u32 id,const u32 *msg) {
    int direction=0;
    if (id==0x200C1) {
        u32 p=msg[3] && !(msg[3]&3) ? MEM32(msg[3]+4) : 0;
        if (p && !(p&3)) direction=(s32)MEM32(p);
    } else if (id-0x400D6u<4u) {
        int x,y;
        if (g_pb_down!=1 || !pb_read_touch_xy(msg,&x,&y) ||
            ((u32)(x-g_pb_down_x+32)<=64 && (u32)(y-g_pb_down_y+32)<=64)) return 1;
        g_pb_down=2;
        direction=(id&1) ? -1 : 1;
    } else return 0;
    if (direction==1 || direction==-1) {
        share_page(direction);
        request_pb_redraw();
    }
    return 1;
}
