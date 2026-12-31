#ifndef M1_RATIO_H
#define M1_RATIO_H
enum { RATIO_BASE=10, RATIO_LIMIT=20 };
extern volatile u32 ratio_choice;
/* Half steps above unity. Zero always means native framing. */
enum { ZOOM_LIMIT=6 };
extern volatile u32 digital_zoom;
u32 photo_zoom(void);
u32 ratio_count(void),ratio_active(void),ratio_parse(const char *s);
int ratio_select(u32 i),ratio_add(u32 pair),ratio_delete(u32 i);
void ratio_load(void),ratio_text(char *s,u32 i),ratio_mask(volatile u8 *p);
#endif
