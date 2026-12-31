/* Dedicated Yi M1 Mutual Transfer Alliance (互传联盟) engine.
 * The GUI owns the AP lifecycle. Only the file worker uses sockets; it
 * yields the queue while waiting for radio startup and phone association.
 *   - Detailed diagnostic log flushed incrementally to SD card root: \MTA.LOG. */
#include "mta_ui.h"
#include "mta_dev.h"
#include "mta_crypto.h"
#include "mta_tls.h"
#include "mta_proto.h"
#include "mta_sock.h"
#include "mta_wifi.h"
#include "mta_ble.h"
#include "../module/xh.h"
#ifdef SHARE_END
#include "share_picker.h"
#endif

#ifdef LUT_PAGE
#pragma clang attribute push(__attribute__((noinline)), apply_to=function)
#endif

#ifndef MTA_RAM
#define MTA_RAM       0x41650000u
#endif
#ifdef EXT32PLUS
#define MTA_LOG_BUF   (MTA_RAM + 0x0000u)
#ifdef LUT_PAGE
/* 0xc00..0x2fff now holds the card bank. Stream ZIP in the former
 * 8-slot bank, aligned inside the gap between M9 and its gamma tables. */
#define MTA_LOG_MAX   0x0C00u
#ifdef SHARE_END
#define MTA_ZIP_BUF   SHARE_BLOCK
#define MTA_ZIP_SIZE  SHARE_BYTES
#else
#define MTA_ZIP_BUF   0x4164D780u  /* follows photo guides and shutter labels */
#ifdef ISP_CODE
_Static_assert(ISP_CODE>=0x0164D980u && ISP_CODE<=0x0164DF00u,"Invalid ISP code boundary");
#define MTA_ZIP_SIZE  (VIEW+ISP_CODE-MTA_ZIP_BUF)
#else
#define MTA_ZIP_SIZE  0x0780u
_Static_assert(MTA_ZIP_BUF+MTA_ZIP_SIZE==0x4164DF00u,"ZIP overlaps M9");
#endif
#endif
#else
#define MTA_LOG_MAX   0x1000u
#define MTA_ZIP_BUF   (MTA_RAM + 0x1000u)
#define MTA_ZIP_SIZE  0x2000u
#endif
#define MTA_TLS_WS    ((mta_tls_conn *)(MTA_RAM + 0x3000u))
#define MTA_TLS_DL    ((mta_tls_conn *)(MTA_RAM + 0x4C00u))
_Static_assert(sizeof(mta_tls_conn) <= 0x1C00u, "mta_tls_conn exceeds 7KB slot");
#else
#define MTA_LOG_BUF   (MTA_RAM + 0x0000u)
#define MTA_LOG_MAX   0x4000u
#define MTA_ZIP_BUF   (MTA_RAM + 0x4000u)
#define MTA_ZIP_SIZE  0x4000u
#define MTA_TLS_WS    ((mta_tls_conn *)(MTA_RAM + 0x8000u))
#define MTA_TLS_DL    ((mta_tls_conn *)(MTA_RAM + 0xA000u))
#endif

#define FW_VER_MEM    0x00834674u
#define BATTERY_MEM   MEM32(0xC14010C4)
#define DCIM_FOLDER   ((volatile const char *)0xC14038D4u)

typedef void (*fn_dcf_scan_t)(u32);
typedef int  (*fn_dcf_count_t)(void);
typedef void (*fn_dcf_sel_t)(int);
typedef void (*fn_dcf_load_t)(void);
typedef void (*fn_dcf_entry_t)(char *out20, int idx);

#define FW_DCF_SCAN   ((fn_dcf_scan_t)0x000F36A8u)
#define FW_DCF_COUNT  ((fn_dcf_count_t)0x00032A98u)
#define FW_DCF_SEL    ((fn_dcf_sel_t)0x000F6D2Cu)
#define FW_DCF_LOAD   ((fn_dcf_load_t)0x000F6DF0u)
#define FW_DCF_ENTRY  ((fn_dcf_entry_t)0x0002BFF0u)

extern s32 whole_file(char *path, const void *data, u32 n);

struct mta_status mta_st;

static mta_ble_dev g_devs[MTA_BLE_MAX_DEVS];
static mta_raw_ev g_raw_evs[MTA_RAW_EV_MAX];
static mta_file_item g_files[10];
static mta_device_info g_peer_info;
static mta_rng_ctx g_rng;
static uint32_t g_log_len;
static uint32_t g_mta_flushed;
static char g_target_path[64];
#ifdef SHARE_END
static volatile uint8_t g_batch_count, g_pending_scan, g_full_scan;
_Static_assert(SHARE_LIMIT==sizeof(g_files)/sizeof(*g_files),"batch file count");
#endif

void mta_set_target_file(const char *path) {
    if (!path || !path[0]) {
        g_target_path[0] = 0;
        return;
    }
    int i = 0;
    while (path[i] && i + 1 < (int)sizeof(g_target_path)) {
        g_target_path[i] = path[i];
        i++;
    }
    g_target_path[i] = 0;
}

static volatile uint32_t g_job_kind; /* 1 scan, 2 flush, 3 handshake, 4 TCP, 5 re-offer */
static volatile uint32_t g_stop;
static volatile uint8_t g_scan_only;
static volatile uint8_t g_skip_ble_scan;
static volatile uint32_t g_mode;
static volatile uint32_t g_dev_idx;
static volatile uint32_t g_ap_wait_t0;
static volatile uint32_t g_last_wst;  /* 0 unset, else wst + 1 */
static volatile uint8_t g_saw_ap_up;
static volatile uint8_t g_mta_owns_ap;
static volatile uint32_t g_stop_wait_t0;
static volatile uint8_t g_handshake_done;
static volatile uint8_t g_reoffer_cnt;
static volatile uint32_t g_last_offer_t0;
static char g_sender_id[17];
static volatile int32_t  g_srv_fd;    /* 0 closed, else fd + 1 */
static volatile int32_t  g_ws_fd;     /* 0 closed, else fd + 1 */
static volatile int32_t  g_pending_fd; /* accepted, no TLS data yet */
static volatile uint32_t g_accept_t0;
static volatile uint32_t g_ws_stage;  /* 0 wait ws, 1 wait vn ack, 2 wait status, 3 dl done */
static volatile uint32_t g_dl_done_t0;
static volatile uint32_t g_srv_t0;
static volatile uint32_t g_worker_busy;

enum {
    AP_SETTLE_MS = 1100, AP_READY_MS = 5000, OFFER_MS = 20000,
    JOIN_MS = 25000, CONNECT_MS = 15000, TRANSFER_IDLE_MS = 60000,
    IO_IDLE_MS = 5000, MAX_RPC_FD = 31
};

/* ----------------------------------------------------------- \MTA.LOG (SD root) */
#ifndef LUT_COLD
#define LUT_COLD
#endif
LUT_COLD static void log_ch(char c) {
    if (g_log_len + 1 < MTA_LOG_MAX) {
        ((volatile char *)MTA_LOG_BUF)[g_log_len++] = c;
        ((volatile char *)MTA_LOG_BUF)[g_log_len] = 0;
    }
}

static void mta_log_wrap_if_needed(void) {
    if (g_log_len < MTA_LOG_MAX - 512u) return;
    volatile char *buf = (volatile char *)MTA_LOG_BUF;
    uint32_t total = g_log_len;
    uint32_t cut = total >> 1;
    while (cut < total && buf[cut] != '\n') cut++;
    if (cut < total) cut++;
    else cut = total >> 1;
    static const char WRAP_HDR[] = "--- WRAP ---\r\n";
    uint32_t hlen = sizeof(WRAP_HDR) - 1u;
    uint32_t keep = total - cut;
    for (uint32_t i = 0u; i < keep; i++) buf[hlen + i] = buf[cut + i];
    for (uint32_t i = 0u; i < hlen; i++) buf[i] = WRAP_HDR[i];
    g_log_len = hlen + keep;
    buf[g_log_len] = 0;
    if (g_mta_flushed >= cut) g_mta_flushed = hlen + (g_mta_flushed - cut);
    else g_mta_flushed = hlen;
}
LUT_COLD static void log_raw(const char *s) { while (*s) log_ch(*s++); }
LUT_COLD static void log_nl(void) { log_ch('\r'); log_ch('\n'); }
LUT_COLD static void log_hex(uint32_t v, int digits) {
    static const char HX[] = "0123456789ABCDEF";
    for (int i = digits - 1; i >= 0; i--)
        log_ch(HX[(v >> (i * 4)) & 0xFu]);
}
LUT_COLD static void log_dec(uint32_t v) {
    char tmp[12]; int n = 0;
    if (!v) { log_ch('0'); return; }
    while (v) { tmp[n++] = (char)('0' + (v % 10u)); v /= 10u; }
    while (n > 0) log_ch(tmp[--n]);
}
static void log_sdec(int32_t v) {
    if (v < 0) { log_ch('-'); log_dec((uint32_t)(-v)); }
    else log_dec((uint32_t)v);
}
LUT_COLD static void mta_log(const char *s) {
    log_raw("["); log_dec(now_ms()); log_raw("] ");
    log_raw(s); log_nl();
}
const void *mta_log_ptr(void) { return (const void *)MTA_LOG_BUF; }
uint32_t    mta_log_size(void) { return g_log_len; }

static void mta_log_flush_sync(void) {
    if (g_log_len > g_mta_flushed) {
        if (dev_sd_append_log("\\MTA.LOG", (const char *)MTA_LOG_BUF + g_mta_flushed, g_log_len - g_mta_flushed) > 0)
            g_mta_flushed = g_log_len;
    }
    mta_log_wrap_if_needed();
}
static void log_env_header(const char *title) {
    mta_log_wrap_if_needed();
    char mac[18];
    m1_wifi_get_mac_str(mac);
    log_raw("=== "); log_raw(title); log_raw(" ==="); log_nl();
    log_raw("FW="); log_raw((const char *)FW_VER_MEM);
    log_raw(" BAT="); log_dec(BATTERY_MEM);
    log_raw(" MAC="); log_raw(mac);
    log_raw(" WIFI_ST="); log_dec((uint32_t)m1_wifi_state());
    log_raw(" T="); log_dec(now_ms());
    log_nl();
}
static void log_mac6(const uint8_t m[6]) {
    for (int i = 0; i < 6; i++) {
        log_hex(m[i], 2);
        if (i < 5) log_ch(':');
    }
}
static void log_scan_report(int n, const mta_scan_diag *d) {
    log_raw("BLE DIAG: bt_inited="); log_dec(d->bt_inited);
    log_raw(" cmd_pend="); log_dec(d->cmd_pend_pre);
    log_raw(" r0(dis)="); log_sdec(d->r0_dis);
    log_raw(" r1(0x200B)="); log_sdec(d->r1_param);
    log_raw(" st1=0x"); log_hex(d->st1_param, 2);
    log_raw(" r2(0x200C)="); log_sdec(d->r2_en);
    log_raw(" st2=0x"); log_hex(d->st2_en, 2);
    log_raw(" cb_total="); log_dec(d->cb_total);
    log_raw(" raw_saved="); log_sdec(d->raw_saved);
    log_raw(" devs="); log_sdec(n);
    log_nl();

    for (int i = 0; i < d->raw_saved && n==0; i++) {
        log_raw("  EV#"); log_dec(g_raw_evs[i].seq);
        log_raw(" type=0x"); log_hex(g_raw_evs[i].etype, 8);
        log_raw(" hex=");
        for (int b = 0; b < 76; b++) log_hex(g_raw_evs[i].bytes[b], 2);
        log_nl();
    }
    for (int i = 0; i < n; i++) {
        log_raw("  DEV#"); log_dec((uint32_t)i);
        log_raw(" "); log_mac6(g_devs[i].addr);
        log_raw(" t="); log_dec(g_devs[i].addr_type);
        log_raw(" adv="); log_dec(g_devs[i].adv_type);
        log_raw(" rssi="); log_sdec(g_devs[i].rssi);
        log_raw(" mta=v"); log_dec(g_devs[i].mta_ver);
        if (g_devs[i].sender_id[0]) {
            log_raw(" id="); log_raw(g_devs[i].sender_id);
        }
        log_raw(" name=\""); log_raw(g_devs[i].name); log_raw("\"");
        log_nl();
    }
}

/* ----------------------------------------------------------- Real /DCIM/ scanner */
static int trim_copy(char *dst, int cap, const char *src, int max_in) {
    int n = 0;
    for (int i = 0; i < max_in && n + 1 < cap; i++) {
        char c = src[i];
        if (!c || c == ' ') break;
        dst[n++] = c;
    }
    dst[n] = 0;
    return n;
}

/* Use the entire SD file for both passes, including Live frames and audio
 * after the JPEG end marker. The DCF photo length is not sufficient. */
static u32 prepare_file(int index) {
    mta_file_item *fi = &g_files[index];
    u32 fh[4] = {0};
    if (file_open(fh, fi->path, 0u)) return 0;
    u32 sz = file_size(fh);
    file_close(fh);
    const char *bn = fi->path;
    for (const char *p = bn; *p; p++)
        if (*p == '\\' || *p == '/') bn = p + 1;
    size_t len = mta_strlen(bn);
    if (!sz || len < 4 || len + 3 > sizeof(fi->name)) return 0;
    fi->name[0] = (char)('0' + index);
    fi->name[1] = '/';
    mta_memcpy(fi->name + 2, bn, len + 1);
    const char *ext = bn + len - 3;
    int video = (ext[0] == 'M' || ext[0] == 'm') && (ext[1] == 'P' || ext[1] == 'p') && ext[2] == '4';
    mta_strcopy(fi->mime, video ? "video/mp4" : "image/jpeg", sizeof(fi->mime));
    fi->size = sz;
    return sz;
}

static int scan_latest_dcim_files(int max_files) {
    if (max_files > 10) max_files = 10;
    mta_st.file_count = 0;
    mta_st.total_bytes = 0;
#ifdef SHARE_END
    if (g_batch_count) {
        unsigned count=g_batch_count;
        g_batch_count=0;
        u32 bytes=0;
        for (unsigned i=0;i<count;i++) {
            if (g_stop) return 0;
            u32 n=prepare_file(i);
            /* Leave room for every local/central directory entry and EOCD. */
            if (!n || n>0xfffff800u-bytes) return 0;
            bytes+=n;
        }
        mta_st.total_bytes=bytes;
        mta_st.file_count=count;
        return count;
    }
#endif
    mta_memset(g_files, 0, sizeof(g_files));

    if (g_target_path[0] != 0) {
        mta_strcopy(g_files[0].path, g_target_path, sizeof(g_files[0].path));
        g_target_path[0] = 0;
        mta_st.total_bytes = prepare_file(0);
        mta_st.file_count = mta_st.total_bytes != 0;
        return (int)mta_st.file_count; /* Never substitute a different photo. */
    }

    FW_DCF_SCAN(0);
    int total = FW_DCF_COUNT();
    log_raw("DCIM scan: total="); log_sdec(total); log_nl();
    if (total <= 0) return 0;

    int count = 0;
    uint32_t total_bytes = 0;
    for (int idx = total - 1; idx >= 0 && count < max_files; idx--) {
        char entry[20];
        mta_memset(entry, 0, sizeof(entry));
        FW_DCF_SEL(idx);
        FW_DCF_LOAD();
        FW_DCF_ENTRY(entry, idx);

        char folder[12], name[12], ext[8];
        char fraw[8];
        for (int k = 0; k < 8; k++) fraw[k] = DCIM_FOLDER[k];
        if (trim_copy(folder, sizeof(folder), fraw, 8) == 0) continue;
        if (trim_copy(name, sizeof(name), entry, 8) == 0) continue;
        if (trim_copy(ext, sizeof(ext), entry + 8, 3) == 0) continue;

        /* Build SD path: \DCIM\<folder>\<name>.<ext> */
        mta_file_item *fi = &g_files[count];
        int p = 0;
        const char *pfx = "\\DCIM\\";
        while (*pfx) fi->path[p++] = *pfx++;
        for (int k = 0; folder[k]; k++) fi->path[p++] = folder[k];
        fi->path[p++] = '\\';
        for (int k = 0; name[k]; k++) fi->path[p++] = name[k];
        fi->path[p++] = '.';
        for (int k = 0; ext[k]; k++) fi->path[p++] = ext[k];
        fi->path[p] = 0;

        u32 sz = prepare_file(count);
        if (sz == 0) continue;
        total_bytes += sz;
        log_raw("  FILE#"); log_dec((uint32_t)count);
        log_raw(" path="); log_raw(fi->path);
        log_raw(" size="); log_dec(sz);
        log_nl();
        count++;
    }

    mta_st.file_count = (uint32_t)count;
    mta_st.total_bytes = total_bytes;
    return count;
}

/* ----------------------------------------------------------- Worker posting */
static void mta_worker_entry(u32 *arg) {
    (void)arg;
    mta_step();
}

static int post_job(uint32_t kind) {
    if (g_worker_busy) return 0;
    g_job_kind = kind;
    g_worker_busy = 1;
    u32 a = kind;
    if (file_job(mta_worker_entry, &a, 4)) {
        g_job_kind=0;
        if (kind==1) { mta_st.err=-4; mta_st.state=6; }
        if (kind==3) g_handshake_done=0;
        g_worker_busy=0;
        return 0;
    }
    return 1;
}

static void close_ws_socket(void) {
    int err = 0;
    if (g_ws_fd > 0) {
        if (!g_stop) mta_tls_close(MTA_TLS_WS);
        m1_closesocket((int)(g_ws_fd - 1), &err);
        g_ws_fd = 0;
    }
}

static void close_sockets(void) {
    int err = 0;
    if (g_pending_fd > 0) {
        m1_closesocket(g_pending_fd - 1, &err);
        g_pending_fd = 0;
    }
    close_ws_socket();
    if (g_srv_fd > 0) {
        m1_closesocket((int)(g_srv_fd - 1), &err);
        g_srv_fd = 0;
    }
}

/* ----------------------------------------------------------- TLS / File I/O */
/* CPU1's select RPC copies one 32-bit mask, even though the SDK type is
 * larger. Do not call recv on an incomplete TLS record without polling. */
static int socket_ready(int fd, int writing) {
    if ((unsigned)fd > MAX_RPC_FD) return 0;
    u32 start = now_ms();
    for (unsigned n=0; n<100 && !g_stop; n++) {
        struct m1_fd_set mask;
        struct m1_timeval tv = {0, 50000};
        int err = 0;
        m1_fd_zero(&mask);
        m1_fd_set(fd, &mask);
        u32 t = now_ms();
        int rc = m1_select(fd+1, writing ? 0 : &mask, writing ? &mask : 0, 0, &tv, &err);
        if (g_stop) return 0;
        if (rc > 0 && m1_fd_isset(fd, &mask)) return 1;
        if (rc < 0 || now_ms()-start >= IO_IDLE_MS) break;
        u32 elapsed = now_ms()-t;
        if (elapsed < 50u) dly_tsk(50u-elapsed);
    }
    if (!g_stop) {
        mta_log(writing ? "TX stalled" : "RX stalled");
        mta_st.err = -8;
        g_stop = 1;
    }
    return 0;
}

static int m1_tls_rd(void *ctx, uint8_t *buf, int len) {
    int fd = (int)(uintptr_t)ctx, err = 0;
    if (!socket_ready(fd, 0)) return -1;
    int n = m1_recv(fd, buf, len, 0, &err);
    if (n > 0) g_srv_t0 = now_ms();
    return n;
}
static int m1_tls_wr(void *ctx, const uint8_t *buf, int len) {
    int fd = (int)(uintptr_t)ctx, err = 0;
    if (!socket_ready(fd, 1)) return -1;
    int n = m1_send(fd, buf, len, 0, &err);
    if (n > 0) g_srv_t0 = now_ms();
    return n;
}
static u32 g_rd_fh[4];
static uint32_t g_rd_open;
static int g_rd_idx;
static uint32_t g_rd_pos;

static void m1_file_rd_close(void) {
    if (g_rd_open) {
        file_close(g_rd_fh);
        g_rd_open = 0u;
    }
}

static int m1_file_rd(void *ctx, int idx, uint32_t off, uint8_t *buf, int len) {
    (void)ctx;
    if (g_stop || idx < 0 || idx >= (int)mta_st.file_count) return -1;
    if (g_rd_open && (g_rd_idx != idx || g_rd_pos != off))
        m1_file_rd_close();
    if (!g_rd_open) {
        mta_memset(g_rd_fh, 0, sizeof(g_rd_fh));
        if (file_open(g_rd_fh, g_files[idx].path, 0u) != 0) return -2;
        if (off > 0u) {
            u32 res[2];
            g_rd_fh[1] = off;
            g_rd_fh[2] = 0u;
            if (file_seek(g_rd_fh, 0u, res)) {
                file_close(g_rd_fh);
                return -2;
            }
        }
        g_rd_open = 1u;
        g_rd_idx = idx;
        g_rd_pos = off;
    }
    int got = file_read(g_rd_fh, buf, (u32)len) ? -1 : (int)g_rd_fh[3];
    if (got > len) got = -1;
    if (got > 0) {
        g_rd_pos += (uint32_t)got;
        g_srv_t0 = now_ms(); /* ZIP checksum pass also counts as progress. */
    }
    if (got <= 0 || g_rd_pos >= g_files[idx].size)
        m1_file_rd_close();
    return got;
}
static void on_progress(void *ctx, uint32_t sent, uint32_t total) {
    (void)ctx;
    mta_st.sent_bytes = sent;
    mta_st.total_bytes = total;
}

static void seed_rng(void) {
    uint32_t t = now_ms();
    uint8_t s[16];
    for (int i = 0; i < 4; i++) {
        s[i] = (uint8_t)(t >> (i * 8));
        s[4 + i] = (uint8_t)(t ^ (0xA55A0000u + (uint32_t)i * 31u));
        s[8 + i] = (uint8_t)(mta_st.dev_count + (uint32_t)i);
        s[12 + i] = (uint8_t)(0x4D + i);
    }
    mta_rng_seed(&g_rng, s, sizeof(s));
}

int mta_get_dev_label(uint32_t idx, char *out, int cap) {
    if (!out || cap < 8 || idx >= mta_st.dev_count || !g_devs[idx].is_mta)
        return 0;
    const mta_ble_dev *d = &g_devs[idx];
    const char *pfx = "MTA ";
    if (d->brand_id == 30 || d->mta_ver == 3) pfx = "MI ";
    else if (d->brand_id >= 41 && d->brand_id <= 45) pfx = "1+ ";
    else if (d->brand_id >= 10 && d->brand_id <= 19) pfx = "OP ";
    else if (d->brand_id >= 20 && d->brand_id <= 29) pfx = "VV ";
    else if ((d->brand_id >= 140 && d->brand_id <= 149) || (d->brand_id >= 80 && d->brand_id <= 89)) pfx = "HR ";
    else if (d->brand_id >= 50 && d->brand_id <= 59) pfx = "MZ ";

    int p = 0;
    while (*pfx && p + 1 < cap) out[p++] = *pfx++;

    int an = 0;
    for (int i = 0; d->name[i] && an < 16 && p + 1 < cap; i++) {
        uint8_t c = (uint8_t)d->name[i];
        if (c >= 0x20 && c <= 0x7E) {
            out[p++] = (char)c;
            an++;
        }
    }
    if (an == 0 && p + 5 < cap) {
        static const char HX[] = "0123456789ABCDEF";
        out[p++] = HX[d->addr[4] >> 4];
        out[p++] = HX[d->addr[4] & 15];
        out[p++] = ':';
        out[p++] = HX[d->addr[5] >> 4];
        out[p++] = HX[d->addr[5] & 15];
    }

    int r = (int)d->rssi;
    if (r < 0) r = -r;
    if (p + 2 < cap) {
        out[p++] = ' ';
        out[p++] = '-';
        char tmp[6]; int tn = 0;
        if (r == 0) tmp[tn++] = '0';
        while (r > 0 && tn < 5) { tmp[tn++] = (char)('0' + (r % 10)); r /= 10; }
        while (tn > 0 && p + 1 < cap) out[p++] = tmp[--tn];
    }
    out[p] = 0;
    return 1;
}

/* ----------------------------------------------------------- Public triggers */
static void release_ap(void) {
    if (g_mta_owns_ap) {
        m1_wifi_stop_ap();
        g_mta_owns_ap = 0;
    }
}

static void start_scan(int full) {
    if (mta_st.state >= 1 && mta_st.state <= 4) return;
#ifdef SHARE_END
    if (g_worker_busy || g_srv_fd || g_ws_fd) { g_pending_scan=full ? 2 : 1; return; }
    g_pending_scan=0;
    g_full_scan=full;
    g_dev_idx=MTA_BLE_MAX_DEVS;
    g_batch_count=0;
#else
    (void)full;
#endif
    g_target_path[0]=0;
    mta_st.dev_count=mta_st.mta_count=0;
    mta_st.sent_bytes=mta_st.total_bytes=mta_st.file_count=0;
    if (g_mta_owns_ap) release_ap();
#ifdef SHARE_END
    else if (!m1_wifi_is_stopping()) dev_wifi_force_stop();
#endif
    g_stop = 0;
    g_scan_only = 1;
    g_skip_ble_scan = 0;
    mta_st.err = 0;
    mta_st.state = 1;
    log_env_header("YI M1 MTA SCAN START");
    post_job(1);
}

void mta_start_scan(void) { start_scan(0); }
#ifdef SHARE_END
void mta_scan_full(void) { start_scan(1); }
uint32_t mta_retry_target(void) {
    return !g_worker_busy && !g_pending_scan && !g_srv_fd && !g_ws_fd && g_skip_ble_scan ? g_dev_idx : MTA_BLE_MAX_DEVS;
}
uint32_t mta_requested(void) { return g_ws_stage >= 2; }
#endif

static void start_send(uint32_t mode, uint32_t dev_idx, int selected) {
    if (g_worker_busy || g_srv_fd || g_ws_fd || (mta_st.state >= 1 && mta_st.state <= 4)) return;
#ifdef SHARE_END
    if (g_pending_scan) return;
    if (mode!=3) g_batch_count=0;
#endif
    release_ap();
    g_stop_wait_t0 = 0;
    g_stop = 0;
    g_scan_only = 0;
    g_skip_ble_scan = selected;
    g_mode = mode;
    g_dev_idx = dev_idx;
    g_saw_ap_up = 0;
    g_last_wst = 0;
    g_handshake_done = 0;
    g_ws_stage = 0;
    g_dl_done_t0 = 0;
    mta_st.err = 0;
    mta_st.sent_bytes = 0;
    mta_st.total_bytes=mta_st.file_count=0;
    mta_st.state = 1;
    g_reoffer_cnt = 0;
    g_last_offer_t0 = 0;
    g_sender_id[0] = 0;
    log_env_header("YI M1 MTA SESSION START R2");
    seed_rng();
    post_job(1);
}

void mta_start_send(uint32_t mode, uint32_t dev_idx) {
    start_send(mode, dev_idx, 0);
}

void mta_start_send_dev(uint32_t mode, uint32_t dev_idx) {
    if (dev_idx < mta_st.dev_count && g_devs[dev_idx].is_mta)
        start_send(mode, dev_idx, 1);
}

#ifdef SHARE_END
void mta_start_batch(uint32_t dev,const share_path *paths,unsigned count) {
    if (!count || count>SHARE_LIMIT || dev>=mta_st.dev_count || !g_devs[dev].is_mta ||
        g_pending_scan || g_worker_busy || (mta_st.state>=1 && mta_st.state<=4)) return;
    g_target_path[0]=0;
    for (unsigned i=0;i<count;i++) {
        if (!paths[i][0] || paths[i][sizeof(share_path)-1]) return;
        mta_memcpy(g_files[i].path,paths[i],sizeof(share_path));
    }
    g_batch_count=count;
    start_send(3,dev,1);
}
#endif

/* Never tear down CPU2 underneath an in-flight socket call. The current
 * job (or a queued flush) closes sockets; a later GUI tick drops the AP. */
static void finish_session(int err, const char *reason) {
    if (err) g_stop = 1;
    mta_st.err = err;
    mta_st.state = err ? 6 : 5;
    if (!g_worker_busy) {
        mta_log(reason);
        post_job(2);
    }
}

void mta_stop(void) {
#ifdef SHARE_END
    g_pending_scan=0;
#endif
    if (mta_st.state >= 1 && mta_st.state <= 4) finish_session(-9, "USER STOP");
}

void mta_close_session(void) {
    mta_stop();
    if (!g_worker_busy) g_target_path[0]=0;
}

static int ap_ready(void) {
    /* start_ap sets WIFI_ST=1 itself, before the radio has a channel. */
    if (!MEM32(0xc0a02100u)) return 0;
    u32 p[7];
    m1_wifi_get_cpu2_p2p_status(p);
    u32 ch = p[3] & 255u;
    return p[0]==0x50325021u && p[1] && !p[2] && !p[4] && ch>=1 && ch<=14;
}

/* Called from pages_tick() on GUI/main task (~100 ms) — NEVER blocks! */
void mta_tick(uint32_t restarted) {
    if (restarted) {
        g_worker_busy = 0;
        g_job_kind = 0;
        g_srv_fd = 0;
        g_ws_fd = 0;
        g_pending_fd = 0;
        g_mta_owns_ap = 0;
#ifdef SHARE_END
        g_pending_scan = 0;
#endif
        g_handshake_done = 0;
        g_ws_stage = 0;
        if (mta_st.state >= 1 && mta_st.state <= 4)
            mta_st.state = 0;
        return;
    }

    dev_diag_tick();
    uint32_t st = mta_st.state;
    if ((st == 5 || st == 6) && !g_worker_busy && (g_srv_fd || g_ws_fd)) {
        post_job(2);
        return;
    }
#ifdef SHARE_END
    if (g_pending_scan && !g_worker_busy) {
        start_scan(g_pending_scan==2);
        return;
    }
#endif
    if ((st == 5 || st == 6) && !g_worker_busy) release_ap();

    if (st == 2 && !g_worker_busy) {
        /* Start SoftAP on the GUI task so the worker task is 100% free! */
        if (g_stop) {
            mta_log("Stopped before SoftAP");
            mta_st.state = 6;
            post_job(2);
            return;
        }
        if (m1_wifi_is_stopping()) {
            if (g_stop_wait_t0 == 0) g_stop_wait_t0 = now_ms();
            if (now_ms() - g_stop_wait_t0 >= 3000u) finish_session(-5, "WiFi stop timeout");
            return;
        }
        g_stop_wait_t0 = 0;
        mta_log("Starting SoftAP");
        int ap_ok = m1_wifi_start_ap(MTA_AP_SSID, MTA_AP_PSK);
        if (ap_ok == 1) g_mta_owns_ap = 1;
        log_raw("SoftAP start ret="); log_sdec(ap_ok);
        log_raw(" wifi_st="); log_sdec(m1_wifi_state()); log_nl();
        if (ap_ok != 1) { finish_session(-5, "SoftAP unavailable"); return; }
        g_ap_wait_t0 = now_ms();
        g_last_wst = (uint32_t)(m1_wifi_state() + 1);
        g_saw_ap_up = (m1_wifi_state() >= 1);
        g_handshake_done = 0;
        mta_st.state = 3;
        return;
    }

    if (st == 3) {
        int wst = m1_wifi_state();
        u32 elapsed = now_ms() - g_ap_wait_t0;
        if (g_stop || (g_saw_ap_up && !wst)) {
            finish_session(-5, "SoftAP closed");
            return;
        }
        if (elapsed >= (g_handshake_done ? OFFER_MS : AP_READY_MS)) {
            finish_session(-5, g_handshake_done ? "GATT timeout" : "P2P not ready");
            return;
        }
        if (g_worker_busy) return;
        if ((uint32_t)(wst + 1) != g_last_wst) {
            g_last_wst = (uint32_t)(wst + 1);
            log_raw("["); log_dec(now_ms()); log_raw("] WIFI_ST -> "); log_sdec(wst); log_nl();
            if (wst >= 1) g_saw_ap_up = 1;
        }
        if (!wst || elapsed < AP_SETTLE_MS || !ap_ready()) return;
        if (!g_handshake_done && mta_st.mta_count > 0) {
            mta_log("P2P ready; starting GATT");
            g_handshake_done = 1;
            post_job(3);
            return;
        }
        /* Listen before association so the phone's first SYN can queue. */
        mta_log("Opening TCP/TLS 8443 early (SoftAP up)");
        g_srv_t0 = now_ms();
        mta_st.state = 4;
        post_job(4);
        return;
    }

    if (st == 4) {
        int wst = m1_wifi_state();
        /* A late DHCP event starts a fresh TCP deadline, not the tail of
         * the old association deadline. This also applies during re-offer. */
        int changed = (uint32_t)(wst+1) != g_last_wst;
        if (changed) {
            g_last_wst = (uint32_t)(wst+1);
            if (wst == 2) g_srv_t0 = now_ms();
        }
        u32 last = g_srv_t0;
        u32 idle = now_ms() - last;
        u32 limit = wst != 2 ? JOIN_MS : (g_ws_stage < 2 ? CONNECT_MS : TRANSFER_IDLE_MS);
        if (!wst || idle >= limit || ((g_ws_fd || g_pending_fd) && wst != 2)) {
            if (g_ws_stage == 3) finish_session(0, "Transfer finished");
            else finish_session(-1, !wst || g_ws_fd ? "Connection lost/idle" :
                                wst != 2 ? "Phone join timeout" : "TCP/TLS timeout");
            return;
        }
        if (g_worker_busy) return;
        if (changed) {
            log_raw("["); log_dec(now_ms()); log_raw("] WIFI_ST -> "); log_sdec(wst); log_nl();
            if (wst == 2) {
                mta_log("Phone joined SoftAP (WIFI_ST=2)!");
                dev_log_line("MTA", "phone joined WIFI_ST=2", 1);
            }
            post_job(2);
            return;
        }
        if (g_ws_stage == 3 && now_ms() - g_dl_done_t0 >= 5000u) {
            finish_session(0, "Transfer finished (post-download wait done)");
            return;
        }
        if (wst == 1 && !g_ws_fd && mta_st.mta_count && g_reoffer_cnt < 2 &&
            now_ms() - g_last_offer_t0 >= 8000u && ap_ready()) {
            if (post_job(5)) g_reoffer_cnt++;
            return;
        }
        if (!g_srv_fd || wst == 2) post_job(4);
    }
}

/* The BLE offer and WebSocket request must identify the same sender. */
static const char *sender_id(void) {
    if (!g_sender_id[0]) {
        char mac[18];
        m1_wifi_get_mac_str(mac);
        unsigned p = 0;
        for (unsigned i = 0; i < 17; i++)
            if (mac[i] != ':') g_sender_id[p++] = mac[i];
        mta_memcpy(g_sender_id + 12, "a1b2", 5);
    }
    return g_sender_id;
}

static int offer(uint32_t idx) {
    char mac[18];
    u32 started=now_ms();
    m1_wifi_get_mac_str(mac);
    int rc = m1_ble_handshake(&g_devs[idx], &g_rng, sender_id(), MTA_AP_SSID, MTA_AP_PSK,
                              mac, MTA_PORT_DEFAULT, m1_wifi_get_freq_mhz(), "YI M1",
                              mta_st.file_count, &g_peer_info, &g_stop, mta_log);
    mta_log_wrap_if_needed();
    log_raw("GATT DEV#"); log_dec(idx); log_raw(" rc="); log_sdec(rc);
    log_raw(" ms="); log_dec(now_ms()-started); log_nl();
    return rc;
}

/* A rescan can reorder the device list. A rotated address is only usable
 * when exactly one matching sender ID was advertised. */
static int refresh_target(uint32_t idx) {
    mta_scan_diag diag;
    mta_ble_dev old;
    mta_memcpy(&old, &g_devs[idx], sizeof(old));
    int n = m1_ble_scan(g_devs, MTA_BLE_MAX_DEVS, 2500, &g_stop, g_raw_evs, &diag, mta_log);
    mta_st.dev_count = n > 0 ? (uint32_t)n : 0;
    int match = -1;
    uint32_t count = 0;
    for (int i = 0; i < n; i++) {
        const mta_ble_dev *d = &g_devs[i];
        if (!d->is_mta) continue;
        count++;
        if (mta_memcmp(old.addr, d->addr, 6) == 0 ||
            (old.sender_id[0] && mta_strncmp(old.sender_id, d->sender_id, 5) == 0))
            match = match == -1 ? i : -2;
    }
    mta_st.mta_count = count;
    g_dev_idx = match >= 0 ? (uint32_t)match : MTA_BLE_MAX_DEVS;
    return match >= 0 && !g_stop ? offer((uint32_t)match) : -12;
}

/* Header and WS buffers are dead before the first ZIP read. Reuse the
 * worker block rather than growing the file task's TLS call stack. */
struct control_buffers { char in[768], out[512]; };

void mta_step(void) {
    uint32_t kind = g_job_kind;
    g_job_kind = 0;
    if (g_stop) goto done;

    if (kind == 1) {
        if (!g_skip_ble_scan) {
            for (int w = 0; w < 20 && !g_stop && m1_wifi_is_stopping(); w++)
                dly_tsk(50);
            mta_scan_diag diag;
            u32 scan_ms=4000,started=now_ms();
#ifdef SHARE_END
            if (g_scan_only && !g_full_scan) scan_ms=0; /* adaptive discovery */
#endif
            int n = m1_ble_scan(g_devs, MTA_BLE_MAX_DEVS, scan_ms, &g_stop,
                                g_raw_evs, &diag, mta_log);
            log_raw("BLE scan ms="); log_dec(now_ms()-started); log_nl();
            if (n < 0) {
                mta_st.err = n;
                mta_st.dev_count = 0;
                mta_st.mta_count = 0;
                mta_log("BLE scan aborted/not ready");
                mta_log_flush_sync();
                if (g_scan_only || g_stop) {
                    mta_st.state = 6;
                    g_worker_busy = 0;
                    return;
                }
            } else {
                mta_st.dev_count = (uint32_t)n;
                uint32_t mc = 0;
                for (int i = 0; i < n; i++) if (g_devs[i].is_mta) mc++;
                mta_st.mta_count = mc;
                log_scan_report(n, &diag);
            }
        } else {
            log_raw("Skipping BLE rescan; selected DEV#");
            log_dec(g_dev_idx);
            log_raw(" "); log_mac6(g_devs[g_dev_idx].addr);
            log_nl();
        }

        if (g_scan_only || g_stop) {
            mta_log(g_stop ? "SCAN STOPPED" : "SCAN DONE");
            mta_log_flush_sync();
            mta_st.state = g_stop ? 6 : 5;
        } else {
            int max_f = (g_mode == 0) ? 1 : (g_mode == 1 ? 5 : 10);
            int fn = scan_latest_dcim_files(max_f);
            if (fn <= 0) {
                mta_log("NO DCIM FILES FOUND");
                mta_log_flush_sync();
                mta_st.err = -2;
                mta_st.state = 6;
            } else {
                log_raw("Prepared files="); log_dec(mta_st.file_count);
                log_raw(" bytes="); log_dec(mta_st.total_bytes); log_nl();
                mta_st.state = 2; /* hand off to mta_tick() on GUI task to start SoftAP */
            }
        }
    } else if (kind == 2) {
        mta_log_flush_sync();
    } else if (kind == 3 || kind == 5) {
        if (g_mta_owns_ap && (!m1_wifi_state() || !ap_ready())) {
            mta_log("Radio lost before offer");
            mta_st.err = -5;
            mta_st.state = 6;
            goto done;
        }
        if (kind == 5 && m1_wifi_state() == 2) goto done;
        int rc = -12;
        if (kind == 3) {
            log_raw("P2P freq="); log_dec(m1_wifi_get_freq_mhz()); log_nl();
        } else mta_log("Phone not joined; retry GATT");
        mta_log_flush_sync();
        if (g_skip_ble_scan) {
            uint32_t i = g_dev_idx;
            if (!g_stop && i < mta_st.dev_count && g_devs[i].is_mta) {
                rc = offer(i);
                if (kind == 3 && (rc == -12 || rc == -16) && !g_stop) {
                    dly_tsk(500);
                    if (!g_stop) rc = offer(i);
                    if ((rc == -12 || rc == -16) && !g_stop) {
                        dly_tsk(500);
                        if (!g_stop) rc = refresh_target(i);
                    }
                }
            }
        } else {
            int tries = 0;
            for (uint32_t i = 0; i < mta_st.dev_count && tries < 4 && !g_stop; i++) {
                if (!g_devs[i].is_mta) continue;
                tries++;
                rc = offer(i);
                if (!rc) {
                    g_dev_idx = i;
                    g_skip_ble_scan = 1;
                    break;
                }
            }
        }
        g_last_offer_t0 = now_ms();
        if (kind == 3 && rc && !g_stop) {
            mta_log("GATT failed; no offer delivered");
            mta_st.err = rc;
            mta_st.state = 6;
        }
        mta_log_flush_sync();
    } else if (kind == 4) {
#ifdef SHARE_END
        _Static_assert(sizeof(struct control_buffers) <= SHARE_BYTES, "control scratch");
        struct control_buffers *buf = (struct control_buffers *)SHARE_BLOCK;
#else
        struct control_buffers local, *buf = &local;
#endif
        int err = 0;
        if (g_srv_fd <= 0) {
            int srv = m1_tcp_listen(MTA_PORT_DEFAULT);
            log_raw("m1_tcp_listen(8443) = "); log_sdec(srv); log_nl();
            dev_log_begin("MTA");
            dev_log_str("tcp_listen(8443)="); dev_log_s32(srv);
            dev_log_end(1);
            mta_log_flush_sync();
            if ((unsigned)srv > MAX_RPC_FD) {
                if (srv >= 0) m1_closesocket(srv, &err);
                mta_st.err = srv < 0 ? srv : -6;
                mta_st.state = 6;
                goto done;
            }
            g_srv_fd = srv + 1;
            goto done;
        }
        if (m1_wifi_state() != 2 || g_stop) goto done;

        if (g_pending_fd && now_ms()-g_accept_t0 >= IO_IDLE_MS) {
            mta_log("TLS first byte timeout");
            mta_st.err = -8;
            mta_st.state = 6;
            goto done;
        }
        int sfd = (g_pending_fd ? g_pending_fd : g_srv_fd) - 1;
        int wfd = (g_ws_fd > 0) ? (int)(g_ws_fd - 1) : -1;
        int maxfd = (wfd > sfd) ? wfd : sfd;
        struct m1_fd_set rfds;
        struct m1_timeval tv = {0, 20000}; /* One short poll per GUI tick. */
        m1_fd_zero(&rfds);
        m1_fd_set(sfd, &rfds);
        if (wfd >= 0) m1_fd_set(wfd, &rfds);
        int sr;
        if (wfd >= 0 && MTA_TLS_WS->rx_pos < MTA_TLS_WS->rx_len) {
            m1_fd_zero(&rfds);
            m1_fd_set(wfd, &rfds);
            sr = 1;
        } else sr = m1_select(maxfd + 1, &rfds, 0, 0, &tv, &err);
        if (g_stop) goto done;
        if (sr < 0) {
            log_raw("select error="); log_sdec(err); log_nl();
            mta_st.err = -6;
            mta_st.state = g_ws_stage == 3 ? 5 : 6;
            goto done;
        }

        if (sr > 0 && m1_fd_isset(sfd, &rfds) && !g_pending_fd) {
            struct m1_sockaddr_in cli_sa;
            int alen = 16;
            mta_memset(&cli_sa, 0, sizeof(cli_sa));
            int cli = m1_accept(sfd, &cli_sa, &alen, &err);
            log_raw("accept() = "); log_sdec(cli);
            log_raw(" err="); log_sdec(err); log_nl();
            mta_log_flush_sync();
            if ((unsigned)cli > MAX_RPC_FD || g_stop) {
                if (cli >= 0) m1_closesocket(cli, &err);
                mta_st.err = -6;
                mta_st.state = 6;
                goto done;
            }
            /* A phone may connect and never send its ClientHello. Keep
             * the file queue free between polls until data is readable. */
            g_pending_fd = cli + 1;
            g_accept_t0 = g_srv_t0 = now_ms();
        } else if (sr > 0 && m1_fd_isset(sfd, &rfds)) {
            int cli = sfd;
            g_pending_fd = 0;
            mta_log("TLS first data");
            mta_log_flush_sync();
            {
                mta_tls_conn *tls = (g_ws_fd <= 0) ? MTA_TLS_WS : MTA_TLS_DL;
                uint32_t t0 = now_ms();
                int trc = mta_tls_accept(tls, (void *)(uintptr_t)cli, m1_tls_rd, m1_tls_wr, &g_rng);
                uint32_t tls_ms = now_ms() - t0;
                log_raw("mta_tls_accept() = "); log_sdec(trc);
                log_raw(" ms="); log_dec(tls_ms); log_nl();
                mta_log_flush_sync();
                dev_log_begin("MTA");
                dev_log_str("tls_accept rc="); dev_log_s32(trc);
                dev_log_str(" ms="); dev_log_u32(tls_ms);
                dev_log_end(1);
                if (trc == 0) {
                    char *hdr = buf->in;
                    int hlen = mta_http_read_headers(tls, hdr, sizeof(buf->in));
                    log_raw("HTTP hdr len="); log_sdec(hlen);
                    if (hlen <= 0) {
                        log_raw(" closed=0x"); log_hex((uint32_t)tls->closed, 6);
                    }
                    log_nl();
                    if (!g_ws_fd && hlen > 0 && mta_strncmp(hdr, "GET /websocket", 14) == 0) {
                        g_ws_fd = cli + 1;
                        if (mta_ws_accept(tls, hdr) == 0) {
                            int mn = mta_fmt_version_negotiation(0, 1, buf->out, sizeof(buf->out));
                            if (mn > 0 && !mta_ws_send_text(tls, buf->out, (size_t)mn)) {
                                g_ws_stage = 1;
                                mta_log("WS handshake + versionNegotiation sent");
                            }
                        }
                        if (g_ws_stage != 1) {
                            mta_log("WS negotiation failed");
                            mta_st.err = -7;
                            mta_st.state = 6;
                        }
                    } else if (g_ws_stage == 2 && hlen > 0 && mta_strncmp(hdr, "GET /download", 13) == 0) {
                        mta_log("HTTP /download ZIP stream start");
                        mta_log_flush_sync();
                        u32 started=now_ms();
                        mta_st.sent_bytes=0;
                        int zrc = mta_http_send_zip(tls, g_files, (int)mta_st.file_count,
                                                    NULL, m1_file_rd, on_progress,
                                                    (uint8_t *)MTA_ZIP_BUF, MTA_ZIP_SIZE);
                        m1_file_rd_close();
                        g_srv_t0=now_ms();
                        mta_log_wrap_if_needed();
                        log_raw("HTTP /download rc="); log_sdec(zrc);
                        log_raw(" bytes="); log_dec(mta_st.sent_bytes);
                        log_raw(" ms="); log_dec(g_srv_t0-started); log_nl();
                        dev_log_begin("MTA");
                        dev_log_str("DL rc="); dev_log_s32(zrc);
                        dev_log_str(" sent="); dev_log_u32(mta_st.sent_bytes);
                        dev_log_end(1);
                        mta_tls_close(tls);
                        m1_closesocket(cli, &err);
                        if (zrc == 0) {
                            g_ws_stage = 3;
                            g_dl_done_t0 = now_ms();
                        } else {
                            close_sockets();
                            mta_st.err = zrc;
                            mta_st.state = 6;
                        }
                    } else {
                        mta_log("Unexpected HTTP request or disconnect");
                        mta_tls_close(tls);
                        m1_closesocket(cli, &err);
                    }
                } else {
                    m1_closesocket(cli, &err);
                }
            }
            mta_log_flush_sync();
        } else if (sr > 0 && wfd >= 0 && m1_fd_isset(wfd, &rfds)) {
            char *rx = buf->in;
            int is_close = 0;
            int rlen = mta_ws_recv_text(MTA_TLS_WS, rx, sizeof(buf->in), &is_close);
            if (is_close || rlen < 0) {
                log_raw("WS closed rlen="); log_sdec(rlen);
                log_raw(" close="); log_sdec(is_close); log_nl();
                close_ws_socket();
                if (g_ws_stage == 3) {
                    close_sockets();
                    mta_st.state = 5;
                } else if (g_ws_stage > 0) {
                    close_sockets();
                    mta_st.state = 6;
                }
                mta_log_flush_sync();
            } else if (rlen > 0) {
                char mtype[16], mname[32];
                int mid = 0;
                const char *json = NULL;
                if (mta_ws_parse_msg(rx, mtype, sizeof(mtype), &mid,
                                     mname, sizeof(mname), &json) == 0) {
                    log_raw("WS RX: "); log_raw(mtype); log_ch(':'); log_raw(mname); log_nl();
                    if (mta_strncmp(mtype, "ack", 3) == 0 &&
                        mta_strncmp(mname, "versionNegotiation", 18) == 0 &&
                        g_ws_stage == 1) {
                        int tn = mta_fmt_send_request(1, "1001", sender_id(), "YI M1",
                                                      g_files, (int)mta_st.file_count,
                                                      buf->out, sizeof(buf->out));
                        if (tn > 0 && !mta_ws_send_text(MTA_TLS_WS, buf->out, (size_t)tn)) {
                            g_ws_stage = 2;
                            mta_log("WS TX: sendRequest sent");
                            dev_log_line("MTA", "WS_TX sendRequest", 1);
                        } else {
                            mta_log("WS TX: sendRequest failed");
                            mta_st.err = -7;
                            mta_st.state = 6;
                        }
                    } else if (mta_strncmp(mtype, "action", 6) == 0 &&
                               mta_strncmp(mname, "status", 6) == 0) {
                        char ack[64];
                        int an = mta_fmt_status_ack(mid, ack, sizeof(ack));
                        if (an > 0) mta_ws_send_text(MTA_TLS_WS, ack, (size_t)an);
                        int stype = 0;
                        if (json && mta_json_get_int(json, "type", &stype) == 0) {
                            log_raw("WS status type="); log_sdec(stype); log_nl();
                            if (stype == 1 && g_ws_stage == 3) {
                                mta_log("TRANSFER COMPLETE");
                                close_sockets();
                                mta_st.state = 5;
                            } else if (stype == 3) {
                                mta_log("USER REFUSED");
                                close_sockets();
                                mta_st.err = -3;
                                mta_st.state = 6;
                            }
                        }
                    }
                }
                mta_log_flush_sync();
            }
        }
    }

done:
    if (g_stop || mta_st.state == 5 || mta_st.state == 6) {
        m1_file_rd_close();
        close_sockets();
        g_target_path[0]=0;
        if (g_stop) {
            mta_st.state=6;
            log_raw("Session stopped err="); log_sdec(mta_st.err); log_nl();
        }
        mta_log_flush_sync();
    }
    g_worker_busy = 0;
}
#ifdef LUT_PAGE
#pragma clang attribute pop
#endif
