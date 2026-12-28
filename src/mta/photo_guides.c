/* v149 selects and clears plane 2 before this callback. */
typedef unsigned int u32;
extern void line(u32 x,u32 y,u32 w,u32 h);
extern u32 get_prop(u32 prop);

void photo_guides(void) {
    static const unsigned short sizes[4][2]={{640,480},{720,405},{720,480},{480,480}};
    if (*(volatile u32 *)0xc14c3218!=2) return;
    u32 aspect=*(volatile unsigned char *)0xc14011cc & 3;
    u32 w=sizes[aspect][0],h=sizes[aspect][1],x=(720-w)/2,y=(480-h)/2;
    u32 grid=*(volatile u32 *)0xc151493c;
    if(grid==1) {
        for(u32 i=1;i<=2;i++) {
            line(x+w*i/3,y,1,h);
            line(x,y+h*i/3,w,1);
        }
    } else if(grid==2) {
        line(360,y,1,h);line(x,240,w,1);
    } else if(grid==3) {
        u32 row=y,err=0;
        for(u32 i=0;i<w;i++) {
            line(x+i,row,1,1);line(x+w-1-i,row,1,1);
            err+=h;
            if(err>=w) {row++;err-=w;}
        }
    } else if(grid==4) {
        line(x,y+h*4/30,w,1);line(x,y+h*26/30,w,1);
    }
    u32 meter=get_prop(0x10);
    if(meter!=0 && meter!=2) return;
    /* Pixel-centred even diameters: 42 px spot and 80 px centre-weighted. */
    int radius=meter?40:21,dy=radius-1;
    for(int dx=0;dx<=dy;dx++) {
        if(dx*dx+dy*dy>radius*(radius-1)) dy--;
        for(int i=0;i<8;i++) {
            int a=i&1?dx:dy,b=i&1?dy:dx;
            line(i&2?359-a:360+a,i&4?239-b:240+b,1,1);
        }
    }
}
