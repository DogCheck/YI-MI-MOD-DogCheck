#ifndef M1_RAM_WORDS_H
#define M1_RAM_WORDS_H
#include "../module/mod.h"

/* Validate the whole instruction context before changing any word. */
struct word { u32 address, value; };
#define COUNT(a) (sizeof(a)/sizeof((a)[0]))
static inline int matches(const struct word *words, u32 n)
{
    for (u32 i=0; i<n; ++i)
        if (MEM32(VIEW + words[i].address) != words[i].value) return 0;
    return 1;
}

static inline void write_words(const struct word *words, u32 n)
{
    for (u32 i=0; i<n; ++i) MEM32(VIEW + words[i].address) = words[i].value;
    for (u32 i=0; i<n; ++i) dcache_drop(words[i].address, words[i].address+3);
    icache_flush();
}
#endif
