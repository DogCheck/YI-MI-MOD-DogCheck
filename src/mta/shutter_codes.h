/* One definition per build. Keep read-only tables beside the ISP guard on V50. */
const u32 shutter_codes[60] = {
    77, 72, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 16, 17, 18, 20,
    21, 22, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 40,
    41, 43, 45, 46, 47, 49, 50, 51, 53, 54, 55, 57, 58, 60, 62, 64, 65, 67,
    68, 69, 70, 71
};

const struct word preview_code[]={
    {0x3620AC,0xE12FFF3C},{0x365344,0xE92D4CF0},{0x3653C4,0x1BFFFB25},
    {0x364060,0xE92D4FF2},{0x364064,0xE24DD010},{0x3640AC,0xEBFFFD19},
    {0x363518,0xE92D49F6},{0x3635B4,0xEB001875},{0x3635BC,0xE1C500B0},
    {0x3635C4,0xEBFFF696},{0x3635CC,0xE0440000},{0x3635C8,0xE1D500F0}
};
