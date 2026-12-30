/* Legacy v1/v1.3 builds only. V56 compiles lut_tncs.c instead. */
#include "../module/mod.h"
#include "lut_profile.h"

#define NODES ((const struct node *)0x0092477cu)
struct node {u16 h, luma, chroma, hue, index, weight;};
static const u8 sector[24]={176,191,204,220,0,8,18,21,24,33,45,56,67,72,79,88,109,124,133,138,147,151,156,162};

int isp1_bound(void) {
    return MEM32(0x3e68a4)==0xea14f606u && MEM32(0x3e6da0)==0xea14f4d5u &&
        MEM32(0x3d751c)==0x1b1532b7u && MEM32(0x92477c)==(2337u|(2072u<<16)) &&
        MEM32(0x924898)==(22u|(3788u<<16));
}

#ifdef LUT_ISP_MAIN
int isp13_match(void) {
    static const struct {u32 addr, word;} sites[]={
        {0x3d6cbc,0x1b1534dc},{0x3e5f1c,0xeb14f851},{0x3e6874,0xeb14f608},
        {0x3d7fe0,0x1a153246},{0x3e17f4,0xea150c63},{0x3e17c0,0xea150c79},
        {0x3e16f8,0xea150ce0},{0x3e0bf8,0xea150f73},{0x3e10e8,0xea150e3f},
        {0x3e110c,0xea150e3e},{0x3e0a70,0xea150fed},{0x3e0aa4,0xea150fe9},
        {0x3d7928,0xeb153496},{0x3d7948,0xeb1534bd},{0x3d6ac0,0xeb153810}
    };
    for(u32 i=0;i<sizeof(sites)/sizeof(sites[0]);i++)
        if(MEM32(sites[i].addr)!=sites[i].word) return 0;
    return isp1_bound();
}
#endif

#include "lut_grade.inc"
