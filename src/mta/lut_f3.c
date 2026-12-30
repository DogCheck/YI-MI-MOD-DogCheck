/* The two MAINs have the same loader tag. Only the six ISP sites are writable. */
#include "ram_words.h"
#include "lut_profile.h"

static const struct word stock[]={
    {0x3D6CBC,0x1B003B83},{0x3D751C,0x1B0039BD},{0x3E5F1C,0xE59F2288},
    {0x3E6874,0xEB0001B6},{0x3E68A4,0xE59D2014},{0x3E6DA0,0xE58D0020}
};
#ifdef LUT_STOCK_RESTORE
#include "shutter_codes.h"
static const struct word v1[]={
    {0x3D6CBC,0x1B1534DC},{0x3D751C,0x1B1532B7},{0x3E5F1C,0xEB14F851},
    {0x3E6874,0xEB14F608},{0x3E68A4,0xEA14F606},{0x3E6DA0,0xEA14F4D5},
    {0x92477C,0x08180921},{0x924898,0x0ECC0016}
};
static const struct word before_install[]={
    {0x41464,0xE0810180},{0x262F8,0xEB003628}
};
static int dispatch_unavailable(void) {
    /* Don't re-enable a caller's dispatch lock, or one we failed to take. */
    extern s32 try_dis_dsp(void);
    return MEM32(0xC15BC20C) || try_dis_dsp();
}
static int busy(void) {
    return MOVIE || MEM32(0xC15147C8)-1u<3 || (s32)MEM32(0xC1513908)>0 ||
           MEM32(0xC14098A0) || MEM32(0xC1424B10) || MEM32(0xC1514764) || MEM32(0xC14696E0)==5;
}
static int restore_words(void) {
    write_words(stock,COUNT(stock));
    if (matches(stock,COUNT(stock))) return 1;
    write_words(v1,COUNT(stock));
    return 0;
}

/* Called on the installed photo tick, after the bank was read. Recheck the
 * live state and the two *installed* branches under the dispatch lock. */
u32 stock_isp_resume(volatile u32 *state, u32 tick) {
    if (busy()) return 0;
    if (*state==STOCK_READY) return 1;
    if (*state!=STOCK_WAIT || dispatch_unavailable()) return 0;
    if (PAGE_NOW==PHOTO_PAGE && MEM8(0xC14C76D2)==1 && !busy()) {
        int ok=MEM32(VIEW+0x41464)==0xEA566466 &&
               MEM32(VIEW+0x262F8)==(0xEB000000u|((tick-0x26300u)>>2)) &&
               matches(v1,COUNT(v1)) && restore_words();
        *state=ok ? STOCK_READY : STOCK_FAILED;
    }
    ena_dsp();
    return *state==STOCK_READY;
}
#endif

/* 0 rejects the module, 1 is ready, 2 admits v149 with LUTs deferred. */
__attribute__((used)) u32 stock_isp_match(u32 caller)
{
    if (matches(stock,COUNT(stock))) return 1;
#ifdef LUT_STOCK_RESTORE
    if (caller!=0x91BB10 || dispatch_unavailable()) return 0;
    u32 ok=0;
    if (matches(v1,COUNT(v1)) && matches(before_install,COUNT(before_install)))
        ok=(PAGE_NOW || MEM32(0xC1573F88) || MEM32(0xC1573FB8) || busy()) ? 2 : restore_words();
    ena_dsp();
    return ok;
#else
    (void)caller;
    return 0;
#endif
}
