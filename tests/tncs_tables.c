/* The author file is supplied with -include after its digest is verified. */
#ifndef TNCS_AUTHOR
#include "m1_32cn_tncs_dc1.h"
#include "m1_32cn_tncs_dc1.h"
#endif

_Static_assert(sizeof(M1_CEQ_BLK1) == 384, "CEQ nodes 0..15");
_Static_assert(sizeof(M1_CEQ_BLK2) == 192, "CEQ nodes 16..23");
_Static_assert(sizeof(M1_MAIN_GAMMA_2048) == 4096, "gamma");

const void *const tncs_tables[] = {
    M1_CEQ_BLK1, M1_CEQ_BLK2, M1_MAIN_GAMMA_2048,
#ifdef TNCS_AUTHOR
    M1_RGBLMAT_D65_W, M1_RGBLMAT_STDA_W, M1_MIRED_ALPHA_LUT_W, M1_CSATC_25,
    M1_AWB_PL_BG_LUT_Q10,
#endif
};
