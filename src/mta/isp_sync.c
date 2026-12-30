/* ISP v1 / 3.2-f3 only. Keep the live parameter readers on one gain for
 * the seven passes of 3D7FA0. No change to AE, sensor gain or ctx+0x70. */
#include "ram_words.h"
#include "lut_profile.h"

_Static_assert(offsetof(struct isp_sync_state,epoch)==16, "sync assembly offsets");

/* Enter after the null-context return and 3D60CC. The original CMP and
 * POP are replayed. At entry r4 and r0-r3 are reloaded on both paths.
 * A second configuration never takes a snapshot away from its owner.
 * No stack writes: the vendor uses scratch just below SP. */
__asm__(
    ".text\n.balign 4\n.global sync_enter\nsync_enter:\n"
    "cmp r5,#0\n ldreq r4,[r6,#0x148]\n cmpeq r4,#0\n bne 1f\n"
    "ldr r4,[r6,#0x10]\n cmp r4,#5\n beq 1f\n"
    "ldr r4,=0xc1401123\n ldrb r4,[r4]\n cmp r4,#0\n bne 1f\n"
    "ldr r4,=isp_sync\n ldr r0,[r4]\n cmp r0,#0\n bne 1f\n"
    "str sp,[r4]\n ldr r0,=0xc146f4d8\n ldr r0,[r0]\n str r0,[r4,#4]\n"
    "ldr r0,[r4,#16]\n add r0,r0,#1\n str r0,[r4,#16]\n"
    "1: cmp r5,#1\n ldr pc,=0x3d7fd8\n"
    ".global sync_leave\nsync_leave:\n"
    "mrs r7,cpsr\n ldr r4,=isp_sync\n ldr r5,[r4]\n cmp r5,sp\n bne 2f\n"
    "ldr r5,=0xc146f4d8\n ldr r5,[r5]\n str r5,[r4,#8]\n"
    "ldr r6,[r4,#4]\n cmp r5,r6\n ldrne r5,[r4,#12]\n addne r5,r5,#1\n strne r5,[r4,#12]\n"
    "mov r5,#0\n str r5,[r4]\n"
    "2: msr cpsr_f,r7\n pop {r4-r7,r10,pc}\n"
    /* Only replace literal loads of &H. The original dereferences, including
     * the repeated [sl] reads in 3E0EDC, remain intact. Each of these paths
     * computes its own flags before any conditional instruction. Match the
     * exact stack depth, not a task-wide flag, and never probe the stack. */
    ".macro gain name, reg, depth, next\n.global \\name\n\\name:\n"
    "ldr \\reg,=isp_sync\n ldr \\reg,[\\reg]\n"
    ".if \\depth > 0x3fc\n sub \\reg,\\reg,#0x400\n .endif\n"
    "sub \\reg,\\reg,#(\\depth & 0x3ff)\n cmp \\reg,sp\n"
    "ldreq \\reg,=isp_sync+4\n ldrne \\reg,=0xc146f4d8\n ldr pc,=\\next\n.endm\n"
    "gain gain_a,r3,0x12c,0x3e17f8\n gain gain_b,r0,0x12c,0x3e17c4\n"
    "gain gain_c,r10,0x200,0x3e16fc\n gain gain_d,r1,0x28c,0x3e0bfc\n"
    "gain gain_e,r0,0x3a4,0x3e10ec\n gain gain_f,r1,0x3a4,0x3e1110\n"
    "gain gain_g,r0,0x4d4,0x3e0a74\n gain gain_h,r1,0x4d4,0x3e0aa8\n.ltorg\n"
);

extern void sync_enter(void),sync_leave(void),gain_a(void),gain_b(void),gain_c(void),gain_d(void);
extern void gain_e(void),gain_f(void),gain_g(void),gain_h(void);
static const struct word original[]={
    {0x3e17f4,0xe51f369c},{0x3e17c0,0xe51f0668},{0x3e16f8,0xe51fa5a0},{0x3e0bf8,0xe59f1560},
    {0x3e10e8,0xe59f0070},{0x3e110c,0xe59f104c},{0x3e0a70,0xe59f06e8},{0x3e0aa4,0xe59f16b4},
    {0x3d8028,0xe8bd84f0},{0x3d7fd4,0xe3550001}
};
static const u32 destinations[]={
    (u32)gain_a,(u32)gain_b,(u32)gain_c,(u32)gain_d,(u32)gain_e,(u32)gain_f,
    (u32)gain_g,(u32)gain_h,(u32)sync_leave,(u32)sync_enter
};
_Static_assert(COUNT(destinations)==COUNT(original), "sync site count");

int isp_sync_match(void) {
    static const struct word layout[]={
        {0x3d6cbc,0x1b1534dc},{0x3e5f1c,0xeb14f851},{0x3e6874,0xeb14f608},
        {0x3e1160,0xc146f4d8},{0x3d7fa0,0xe92d44f0},{0x3d8014,0xe12fff33}
    };
    return isp1_bound() && matches(layout,COUNT(layout)) && matches(original,COUNT(original));
}

/* ext_begin already holds the dispatch lock. Publish the entry last. */
void isp_sync_install(void) {
    struct word patch[COUNT(original)];
    if (!isp_sync_match()) return;
    for (u32 i=0;i<COUNT(original);++i) {
        u32 addr=original[i].address, delta=destinations[i]-addr-8;
        if ((delta&3) || delta>=0x2000000) return;
        patch[i]=(struct word){addr,0xea000000u|(delta>>2)};
    }
    write_words(patch,COUNT(patch));
    if (matches(patch,COUNT(patch))) isp_sync.installed=1;
    else write_words(original,COUNT(original));
}
