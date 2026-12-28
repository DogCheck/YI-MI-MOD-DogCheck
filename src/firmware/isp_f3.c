/* 3.2-f3 MAIN. No module RAM, tasks, run-time code writes or new modes.
 * Keep the three instructions inspected/replaced by the v149 installer.
 * All addresses below are for the verified f3 image, not the 3.1-cn example. */
#include <stdint.h>
typedef uint32_t u32;
typedef uint16_t u16;
typedef int32_t s32;

struct node {
    u16 h, luma, chroma, hue;
    u16 index, weight;             /* sample the old layer at this output hue, Q12 */
};
#include "isp_tables.h"

/* The original callers pass a stack-relative block. Run the original callee
 * at the original SP first, including the module's B matrix if installed.
 * r4/r5 hold the context across the RGB/NR calls respectively. */
#define TARGET(ctx, other) \
    "ldr ip,[" ctx ",#0x10]\n cmp ip,#5\n beq " other "\n" \
    "ldr ip,[" ctx ",#0x44]\n cmp ip,#0\n subne ip,ip,#0x28\n cmpne ip,#8\n bhi " other "\n"
__asm__(
    ".text\n.balign 4\n.global matrix_v\nmatrix_v:\n"
    "bl stock_matrix\n" TARGET("r4", "matrix_end")
    "add r0,sp,#12\n mov r1,r4\n bl isp_matrix\n b matrix_end\n"

    ".global nr_v\nnr_v:\n bl stock_nr\n" TARGET("r5", "nr_end")
    "add r0,sp,#8\n ldr r1,[r5,#0x70]\n bl isp_nr\n b nr_end\n"

    /* r1 is gain and r2 is still ctx at the threshold load. Do not change
     * the literal at 3e61ac: other blocks (including stock NR) use it too. */
    ".global sat_v\nsat_v:\n" TARGET("r2", "1f")
    "mov r2,#0\n bx lr\n 1: ldr r2,=0x3e61ac\n ldr r2,[r2]\n bx lr\n"

    /* The old BL sets flags for the conditional green overrides. For other
     * modes tail-call it with the original r0 and return address. */
    ".global green_v\ngreen_v:\n ldr r2,[sp,#20]\n" TARGET("r2", "stock_green")
    "b ceq_join\n"

    /* Standard and the v149 fast path meet here. Keep the subsequent scene
     * handling intact, including the context read displaced by this branch. */
    ".global ceq_v\nceq_v:\n ldr r2,[sp,#20]\n" TARGET("r2", "ceq_end")
    "mov r0,r7\n mov r1,r8\n bl isp_ceq\n ldr r2,[sp,#20]\n b ceq_end\n"

    /* The loader placed these immutable, aligned tables in DRAM at boot.
     * No writes through a cached alias and no per-shot table copy. Only
     * rebase known pointers. Leave other modules' private tables alone. */
    ".global gamma_v\ngamma_v:\n" TARGET("r5", "3f")
    "cmp r4,#1\n bhi 3f\n sub r2,r0,r4,lsl #12\n"
    "ldr r3,=0xc09ef75c\n cmp r2,r3\n moveq ip,#0\n beq 2f\n"
    "ldr ip,[r5,#0x44]\n sub ip,ip,#0x28\n cmp ip,#8\n bhi 3f\n"
    "cmp ip,#0\n ldreq r3,=0xc164df00\n ldrne r3,=0xc16bfa50\n"
    "add r3,r3,ip,lsl #13\n cmp r2,r3\n bne 3f\n add ip,ip,#1\n"
    "2: ldr r0,=gamma_dma\n add r0,r0,ip,lsl #12\n"
    "3: str r0,[sp,#0x20]\n b gamma_end\n .ltorg\n"
);

void isp_matrix(s32 *out, const u32 *ctx) {
    u32 gain = ctx[0x70/4], channel = ctx[0x148/4];
    u32 tier = (gain > 200) + (gain > 400) + (gain > 800);
    u32 alpha = 256;
    if (channel < 2) {
        volatile const u32 *wb = (volatile const u32 *)(0x30210730u + channel * 0x30000u);
        u32 r = wb[0] >> 16, b = wb[1] >> 16;
        if (r - 64 <= 4095 - 64 && b - 64 <= 4095 - 64) {
            /* Same bins as floor((256*R/B - 112)/32), no software divide. */
            u32 i = 0;
            while (i < 10 && (r << 8) >= (144 + 32*i)*b) ++i;
            alpha = mired[i];
        }
    }
    for (int k = 0; k < 9; ++k) {
        int a = stda[9*tier+k], d = d65[9*tier+k];
        out[k] = (a*256 + (d-a)*(int)alpha + 128) >> 8;
    }
}

void isp_nr(u32 *out, u32 gain) {
    if (gain <= 200) {
        out[0] = 0;
    } else if (gain < 3200) {
        out[9] = out[10] = 0;
        if (gain <= 400) {
            out[28] = out[29] = out[30] = out[31] = 1088;
            out[32] = 724;
            out[33] = 1448;
        }
    }
}

/* f3 has seven control words BEFORE the first plane. Source and target
 * arrays for the last eight nodes are separate from the first sixteen. */
static inline u32 *column(u32 *out, unsigned i, unsigned field) {
    return i < 16 ? out + 0x1c/4 + 16*field + i : out + 0x1b8/4 + 8*field + (i-16);
}

static inline s32 lerp(s32 a, s32 b, int w) {
    return a + (((b-a)*w + 2048) >> 12);
}

void isp_ceq(u32 *out, u32 mode) {
    /* Before green override: Standard contains the factory targets, with
     * only edited components changed by V37. Remove the factory response.
     * A compact LUT's neutral record, in contrast, is 512/4096/no turn. */
    int standard = !mode || !out[0x278/4];
    for (unsigned i = 0; i < 24; ++i) {
        u32 *l = column(out,i,3), *c = column(out,i,4), *h = column(out,i,5);
        *h -= *column(out,i,2);
        if (standard) {
            if (i == 11 || i == 12) *h -= i == 11 ? 2075 : 2065;
            if (i >= 11 && i <= 13) *c = (*c * 4096 + 2400) / 4800;
            if (i == 16 || i == 17) {
                *l = (*l * 512 + 210) / 420;
                *c = (*c * 4096 + 2800) / 5600;
            }
            if (i >= 20) {
                *l = (*l * 512 + 230) / 460;
                *c = (*c * 4096 + 2200) / 4400;
            }
        }
    }
    /* Stage the transformed targets in the consumed source columns. This
     * avoids a frame-sized buffer or a mutable global shared by ISP tasks. */
    int prev = 0;
    for (unsigned i = 0; i < 24; ++i) {
        const struct node *n = &nodes[i];
        unsigned a = n->index, b = a == 23 ? 0 : a+1;
        int l = lerp(*column(out,a,3), *column(out,b,3), n->weight);
        int c = lerp(*column(out,a,4), *column(out,b,4), n->weight);
        int h = lerp(*column(out,a,5), *column(out,b,5), n->weight) + n->hue;
        l = (n->luma*l + 256) >> 9;
        c = (n->chroma*c + 2048) >> 12;
        if (h <= prev) h = prev+1;
        if (h > 65512+(int)i) h = 65512+(int)i;
        prev = h;
        *column(out,i,0) = l > 4095 ? 4095 : l;
        *column(out,i,1) = c > 8191 ? 8191 : c;
        *column(out,i,2) = h;
    }
    for (unsigned i = 0; i < 24; ++i) {
        for (unsigned k = 0; k < 3; ++k) *column(out,i,k+3) = *column(out,i,k);
        *column(out,i,0) = 2048;
        *column(out,i,1) = 4096;
        *column(out,i,2) = nodes[i].h;
    }
    /* No factory YGAM. Only a selected film's own tone curve may remain. */
    if (standard) out[0x278/4] = 0;
}
