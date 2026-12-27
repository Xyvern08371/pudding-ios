/* Volatile capture for the single-CPU test. No firmware or storage callbacks. */
#ifndef PUDDING_RAM_LOG_H
#define PUDDING_RAM_LOG_H
#include <stdint.h>
#include <stddef.h>

#define PUDDING_LOG_LIMIT (1024u * 1024u)
struct ram_log {
    uint32_t used;
    uint32_t clipped;
    char bytes[PUDDING_LOG_LIMIT];
};

/* Keep the beginning of this run. Repeated flushes do not append duplicates. */
static void ram_log_capture(struct ram_log *dst, const char *src, uint64_t length)
{
    dst->used = 0;
    dst->clipped = 0;
    if (!src) return;
    uint32_t n = length > sizeof(dst->bytes) ? sizeof(dst->bytes) : (uint32_t)length;
    if (n) memcpy(dst->bytes, src, n);
    dst->used = n;
    dst->clipped = length > n;
}
#endif
