#ifndef SHARE_PICKER_H
#define SHARE_PICKER_H
#include <stdint.h>

/* Serialized file jobs reuse this block for JPEG, negotiation and ZIP.
 * The GUI only reads the separately published thumbnails and selection. */
#define SHARE_BLOCK 0x41622600u
#define SHARE_BYTES 8192u
#define SHARE_TILES 8u
#define SHARE_LIMIT 10u
typedef char share_path[28]; /* \DCIM\100MEDIA\P0000001.JPG */
typedef struct {
    uint32_t page, total, count, drawn;
    volatile uint32_t epoch, published, busy, ready;
    share_path selected[SHARE_LIMIT], path[SHARE_TILES];
    uint8_t image[SHARE_TILES], pixels[SHARE_TILES][80*60/2];
    uint32_t jpeg_pool[1152];
} share_cache;
#define PICK ((share_cache *)(SHARE_BLOCK + SHARE_BYTES))
_Static_assert(SHARE_BLOCK + SHARE_BYTES + sizeof(share_cache) <= SHARE_END,
               "Picker overlaps the module entry");

void share_open(void);
void share_page(int direction);
void share_tick(void);
unsigned share_mark(unsigned slot);
void share_toggle(unsigned slot);
void mta_start_batch(uint32_t dev, const share_path *paths, unsigned count);
void mta_scan_full(void);
uint32_t mta_retry_target(void);
uint32_t mta_requested(void);
#endif
