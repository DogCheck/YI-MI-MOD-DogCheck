/* MAIN owns all base colour, including both DMA selectors. The module only
 * composes a compact grade on its CEQ grid. No ISP RAM restoration. */
#include "../module/mod.h"
#include "lut_profile.h"
#include "tncs_layout.h"

int isp1_bound(void) {
    return MEM32(0x3e68a4)==TNCS_CEQ && MEM32(0x3e6da0)==TNCS_GAMMA &&
           MEM32(0x3d751c)==TNCS_MATRIX;
}

/* The loader tag is shared by several incompatible MAIN revisions. Verify
 * every entry and the whole reserved 12 KiB once, before the v149 installer. */
int tncs_match(void) {
    for(u32 i=0;i<sizeof(tncs_sites)/sizeof(tncs_sites[0]);++i)
        if(MEM32(tncs_sites[i].address)!=tncs_sites[i].word) return 0;
    u32 check=0;
    for(u32 addr=0x924000;addr<0x927000;addr+=4)
        check=((check<<5)|(check>>27))^MEM32(addr);
    return check==TNCS_CHECK;
}

#include "lut_grade.inc"
