/*
 * pudding-loader: act as iBoot for Xiaomi 17 (pudding, SM8850) XNU.
 * Started by `fastboot boot`; writes nothing to storage.
 *
 * The payload (tools/mkpayload.py from ios-sweet: kernel segments with chained
 * fixups already resolved, ADT, optional RAM disk) is embedded in this image.
 * Like ios-sweet's shim/loader.c: copy segments to phys_base + (vmaddr - virt_base),
 * place the ADT and boot_args behind the kernel, jump to the entry with the MMU and
 * caches off and x0 = boot_args (physical). Framebuffer values were measured on this
 * phone by shim/hello (0xfc800000, 1220x2656, stride 4880, ARGB8888, self-refreshing).
 *
 * MMU is off: every access is Device memory (-mstrict-align, 8-byte copies).
 * Linked at 0 and loaded anywhere: no absolute pointers in data.
 *
 * v2: like iBoot, without "-v" among the payload's boot-args the screen shows only the boot
 * logo (logo.S, tools/bootlogo.py) centred on black, and the kernel keeps it there (patch 0206)
 * until iOS presents its first frame. With "-v", or when something goes wrong, text as before.
 */
#include <stdint.h>
#include "pudding_font.h"

void fatal(void) __attribute__((noreturn));

#define FB          0xfc800000ull
#define FB_SIZE     0x2b00000ull
#define FB_W        1220u
#define FB_H        2656u
#define FB_STRIDE   (1220u * 4)
/* Pudding: 5 GiB including the last 1 MiB reserved for panic logs. */
#define RAM_LO      0x8c0000000ull
#define RAM_HI      0xa00000000ull
#ifndef PUD_MD0_BYTES
#define PUD_MD0_BYTES 0ULL
#endif
#define BOOT_LINE_LENGTH 608
#define PAGE_16K    0x4000ull

/* ---- console (from shim/hello) ---- */
#define SCALE  3
#define CW     (8 * SCALE)
#define CH     (16 * SCALE)
#define MARGIN 24
#define BG     0xff102040u
#define WHITE  0xffffffffu
#define YELLOW 0xffffff00u
#define GREEN  0xff40ff40u
#define RED    0xffff4040u
#define BLACK  0xff000000u

static volatile uint32_t *const fb = (volatile uint32_t *)(uintptr_t)FB;
static int row;
static int verbose = 1;     /* text on screen; 0 = the boot logo only */

extern unsigned char _stack_top[];
extern unsigned char _head[];
void pudding_return_stub(void);

void loader_returned(uint64_t log_pa, uint64_t log_len, uint64_t reason,
                     uint64_t esr, uint64_t elr, uint64_t far, uint64_t lr, uint64_t ksp) __attribute__((noreturn));

__asm__(
	".text\n"
	".balign 64\n"
	".globl pudding_return_stub\n"
	"pudding_return_stub:\n"
	"  msr daifset, #0xf\n"
	"  .inst 0xd500409f\n"          /* msr PAN, #0 */
	"  .inst 0xd500407f\n"          /* msr UAO, #0 */
	"  mrs x9, sctlr_el1\n"
	"  bic x9, x9, #0x1\n"          /* MMU off */
	"  bic x9, x9, #0x4\n"          /* D-cache off */
	"  bic x9, x9, #0x1000\n"       /* I-cache off */
	"  msr sctlr_el1, x9\n"
	"  isb\n"
	"  tlbi vmalle1\n"
	"  dsb sy\n"
	"  ic iallu\n"
	"  isb\n"
	"  msr spsel, #1\n"
	"  adr x9, _stack_top\n"
	"  mov sp, x9\n"
	"  b loader_returned\n"
);

static void fill(uint32_t x0, uint32_t y0, uint32_t w, uint32_t h, uint32_t c)
{
	for (uint32_t y = y0; y < y0 + h && y < FB_H; y++) {
		volatile uint32_t *line = fb + y * (FB_STRIDE / 4);
		for (uint32_t x = x0; x < x0 + w && x < FB_W; x++)
			line[x] = c;
	}
}

static void put_char(int col, char ch, uint32_t fg)
{
	if (ch < 0x20 || ch > 0x7e)
		ch = '?';
	const unsigned char *g = font8x16[ch - 0x20];
	uint32_t x0 = MARGIN + col * CW, y0 = MARGIN + row * CH;
	if (x0 + CW > FB_W || y0 + CH > FB_H)
		return;
	for (int gy = 0; gy < 16; gy++)
		for (int gx = 0; gx < 8; gx++)
			fill(x0 + gx * SCALE, y0 + gy * SCALE, SCALE, SCALE,
			    (g[gy] & (0x80 >> gx)) ? fg : BG);
}

static void line(const char *label, const char *text, uint32_t fg)
{
	if (!verbose)
		return;
	int c = 0;
	while (*label)
		put_char(c++, *label++, YELLOW);
	c = 10;
	while (*text)
		put_char(c++, *text++, fg);
	row++;
}

static void hexline(const char *label, uint64_t v)
{
	char b[19];
	b[0] = '0'; b[1] = 'x';
	for (int i = 0; i < 16; i++) {
		unsigned d = (v >> (4 * (15 - i))) & 0xf;
		b[2 + i] = d < 10 ? '0' + d : 'A' + d - 10;
	}
	b[18] = 0;
	line(label, b, WHITE);
}

static int log_has(const volatile unsigned char *s, uint64_t len, const char *needle)
{
	for (uint64_t i = 0; i < len; ++i) {
		uint64_t j = 0;
		while (needle[j] && j < len - i && s[i+j] == (unsigned char)needle[j]) ++j;
		if (!needle[j]) return 1;
	}
	return 0;
}

/* Keep root and register evidence visible even after a verbose panic. */
static int diagnostic_line(const volatile unsigned char *s, uint64_t len)
{
	if (len < 4) return 0;
	if (log_has(s,len,"stage0:") || log_has(s,len,"=== init:") ||
	    log_has(s,len," checks, ") || log_has(s,len,"$ exec ") ||
	    log_has(s,len,"launchd.darwin:") || log_has(s,len,"initproc ") ||
	    log_has(s,len,"dyld[") || log_has(s,len,"dyld:") ||
	    log_has(s,len,"Library not loaded") || log_has(s,len,"Reason: tried") ||
	    log_has(s,len,"exit reason namespace") || log_has(s,len,"hakios: crash")) return 1;
	for (uint64_t i = 0; i + 4 <= len; i++) {
		if (s[i] == 'P' && s[i+1] == 'U' && s[i+2] == 'D' &&
		    (s[i+3] == ' ' || s[i+3] == '2')) return 1;
		if (i + 9 <= len && s[i] == 'B' && s[i+1] == 'S' && s[i+2] == 'D' &&
		    s[i+3] == ' ' && s[i+4] == 'r' && s[i+5] == 'o' && s[i+6] == 'o' &&
		    s[i+7] == 't' && s[i+8] == ':') return 1;
	}
	return 0;
}

static void print_ram_log(uint64_t log_pa, uint64_t log_len)
{
	if (!log_pa || !log_len || log_pa < RAM_LO || log_pa >= RAM_HI)
		return;
	if (log_len > RAM_HI - log_pa)
		log_len = RAM_HI - log_pa;
	const volatile unsigned char *s = (const volatile unsigned char *)(uintptr_t)log_pa;
	int max_cols = (FB_W - 2 * MARGIN) / CW;
	int max_rows = (FB_H - 2 * MARGIN) / CH;
	int avail_rows = max_rows - 2 - row;
	if (avail_rows <= 0)
		return;
	/*
	 * Panic stackshots append compressed binary data to the same RAM log. Take the
	 * last lines made of printable text (at least 90% printable) so binary kcdata
	 * cannot push the actual panic message off the screen.
	 */
	enum { KEEP_LINES = 96 };
	static struct { uint32_t off, len; } keep[KEEP_LINES];
	int count = 0;
	uint64_t p = 0;
	while (p < log_len) {
		uint64_t e = p;
		while (e < log_len && s[e] != '\n')
			e++;
		uint64_t len = e - p;
		while (len > 0 && s[p + len - 1] == '\r')
			len--;
		int good = len > 0 && len <= 300;
		if (good) {
			uint64_t printable = 0;
			for (uint64_t k = 0; k < len; k++) {
				unsigned char c = s[p + k];
				if ((c >= 0x20 && c <= 0x7e) || c == '\t')
					printable++;
			}
			good = printable * 10 >= len * 9;
		}
		if (good) {
			int rows = ((int)len + max_cols - 1) / max_cols;
			if (avail_rows - rows >= 6 && diagnostic_line(s + p, len)) {
				for (int k = 0; k < (int)len; k++) {
					if (k && k % max_cols == 0) row++;
					put_char(k % max_cols, (char)s[p+k], GREEN);
				}
				row++;
				avail_rows -= rows;
				p = e + 1;
				continue;
			}
			if (count == KEEP_LINES) {
				for (int i = 1; i < KEEP_LINES; i++)
					keep[i - 1] = keep[i];
				count--;
			}
			keep[count].off = (uint32_t)p;
			keep[count].len = (uint32_t)len;
			count++;
		}
		p = e + 1;
	}
	/* Work back from the latest text line to fill the remaining rows. */
	int first = count, used = 0;
	for (int i = count - 1; i >= 0; i--) {
		int need = ((int)keep[i].len + max_cols - 1) / max_cols;
		if (need < 1)
			need = 1;
		if (used + need > avail_rows && used > 0)
			break;
		used += need;
		first = i;
	}
	int col = 0;
	for (int i = first; i < count; i++) {
		uint32_t off = keep[i].off, len = keep[i].len;
		while (len && s[off + len - 1] == ' ')
			len--;
		for (uint32_t k = 0; k < len; k++) {
			unsigned char c = s[off + k];
			if (c == '\t')
				c = ' ';
			put_char(col++, (char)c, WHITE);
			if (col >= max_cols) {
				row++;
				col = 0;
			}
		}
		if (col || !len) row++;
		col = 0;
	}
}

void loader_returned(uint64_t log_pa, uint64_t log_len, uint64_t reason,
                     uint64_t esr, uint64_t elr, uint64_t far, uint64_t lr, uint64_t ksp)
{
	verbose = 1;
	row = 2;
	fill(0, 0, FB_W, FB_H, BG);
	line("PUDDING", "XNU returned to loader!", GREEN);
	hexline("REASON", reason);
	hexline("ESR", esr);
	hexline("ELR", elr);
	hexline("FAR", far);
	hexline("LR", lr);
	hexline("KSP", ksp);
	hexline("LOG_PA", log_pa);
	hexline("LOG_LEN", log_len);
	row++;
	print_ram_log(log_pa, log_len);
	line("TIMER", "rebooting to Android in 120 s...", YELLOW);
	uint64_t f, t0, t;
	__asm__ volatile("mrs %0, cntfrq_el0" : "=r"(f));
	__asm__ volatile("mrs %0, cntvct_el0" : "=r"(t0));
	do
		__asm__ volatile("mrs %0, cntvct_el0" : "=r"(t));
	while (t - t0 < 120 * f);
	fatal();
}

/* ---- payload (ios-sweet tools/mkpayload.py layout) ---- */
struct payload_seg {
	uint64_t vmaddr, vmsize, file_off, file_size;
};

struct payload {
	char magic[8];
	uint32_t version, nsegs;
	uint64_t virt_base, entry_va, adt_off, adt_size, kernel_end;
	uint64_t phys_base, mem_size;
	char cmdline[BOOT_LINE_LENGTH];
	struct payload_seg segs[];
};

/* pexpert/pexpert/arm64/boot.h, Revision/Version 2 */
struct boot_video {
	uint64_t v_baseAddr, v_display, v_rowBytes, v_width, v_height, v_depth;
};

struct boot_args {
	uint16_t Revision, Version;
	uint64_t virtBase, physBase, memSize, topOfKernelData;
	struct boot_video Video;
	uint32_t machineType;
	uint64_t deviceTreeP;
	uint32_t deviceTreeLength;
	char CommandLine[BOOT_LINE_LENGTH];
	uint64_t bootFlags, memSizeActual;
};

_Static_assert(__builtin_offsetof(struct payload, segs) == 0x2a8, "payload header layout");
_Static_assert(__builtin_offsetof(struct boot_args, Video) == 40, "boot_args layout");
_Static_assert(__builtin_offsetof(struct boot_args, CommandLine) == 108, "boot_args layout");
_Static_assert(sizeof(struct boot_args) == 736, "boot_args layout");

extern const unsigned char _payload_start[], _payload_end[];
extern const unsigned char _logo_start[], _logo_end[];

/* "-v" as a word among the embedded payload's boot-args; also yes when there is no payload,
 * so that the error is shown. */
static int wants_verbose(void)
{
	const struct payload *p = (const struct payload *)(uintptr_t)_payload_start;
	static const char want[] = "SWEETXNU";
	for (int i = 0; i < 8; i++)
		if (p->magic[i] != want[i])
			return 1;
	const char *c = p->cmdline;
	for (int i = 0; i + 1 < BOOT_LINE_LENGTH && c[i]; i++)
		if (c[i] == '-' && c[i + 1] == 'v' && (i == 0 || c[i - 1] == ' ') &&
		    (i + 2 == BOOT_LINE_LENGTH || c[i + 2] == ' ' || c[i + 2] == 0))
			return 1;
	return 0;
}

/* The logo (tools/bootlogo.py: "PLOGO\0\0\1", width, height, ARGB pixels) centred, as iBoot
 * draws its applelogo. Nothing when logo.S is empty. */
static void draw_logo(void)
{
	const volatile uint32_t *l = (const volatile uint32_t *)(uintptr_t)_logo_start;
	uint64_t n = (uintptr_t)_logo_end - (uintptr_t)_logo_start;
	static const char magic[8] = { 'P', 'L', 'O', 'G', 'O', 0, 0, 1 };
	const volatile unsigned char *m = (const volatile unsigned char *)l;
	if (n < 16)
		return;
	for (int i = 0; i < 8; i++)
		if (m[i] != (unsigned char)magic[i])
			return;
	uint32_t w = l[2], h = l[3];
	if (w > FB_W || h > FB_H || n < 16 + (uint64_t)w * h * 4)
		return;
	uint32_t x0 = (FB_W - w) / 2, y0 = (FB_H - h) / 2;
	for (uint32_t y = 0; y < h; y++) {
		volatile uint32_t *dst = fb + (y0 + y) * (FB_STRIDE / 4) + x0;
		const volatile uint32_t *src = l + 4 + (uint64_t)y * w;
		for (uint32_t x = 0; x < w; x++)
			dst[x] = src[x];
	}
}

static void copy64(uint64_t dst, uint64_t src, uint64_t n)
{
	volatile uint64_t *d = (volatile uint64_t *)(uintptr_t)dst;
	volatile const uint64_t *s = (volatile const uint64_t *)(uintptr_t)src;
	for (uint64_t i = 0; i < (n + 7) / 8; i++)
		d[i] = s[i];
}

static void zero64(uint64_t dst, uint64_t n)
{
	volatile uint64_t *d = (volatile uint64_t *)(uintptr_t)dst;
	for (uint64_t i = 0; i < n / 8; i++)
		d[i] = 0;
}

static int in_ram(uint64_t a, uint64_t n)
{
	return a >= RAM_LO && a < RAM_HI && n <= RAM_HI - a;
}

typedef void (*xnu_entry_t)(uint64_t boot_args_pa);

static const char *boot(void)
{
	uint64_t sctlr;
	__asm__ volatile("mrs %0, sctlr_el1" : "=r"(sctlr));
	hexline("SCTLR", sctlr);
	uint64_t image_base = (uintptr_t)_head;
	uint64_t image_size = *(volatile uint64_t *)(image_base + 16);
	uint64_t linked_end = (uintptr_t)_payload_end;
	uint64_t pl = (uintptr_t)_payload_start;
	if (image_size < (linked_end - image_base) || image_size > 805306368ull - 4096 || image_base > UINT64_MAX - image_size)
		return "bad arm64 image_size";
	uint64_t pl_end = image_base + image_size;
	const struct payload *p = (const struct payload *)(uintptr_t)pl;
	static const char want[] = "SWEETXNU";
	for (int i = 0; i < 8; i++)
		if (p->magic[i] != want[i])
			return "no SWEETXNU payload embedded";
	if (p->version != 1 || (p->adt_off & 7) || (pl & 7) || p->nsegs == 0 || p->nsegs > 64)
		return "bad payload header";
	hexline("PAYLOAD", pl);
	hexline("PHYS", p->phys_base);
	hexline("MEMSIZE", p->mem_size);
	hexline("ENTRY", p->entry_va);
	if (!in_ram(p->phys_base, p->mem_size) || p->phys_base + p->mem_size > RAM_HI - 0x100000)
		return "kernel RAM outside the clean 0x8c0000000 range";
	if (pl_end > p->phys_base && pl < p->phys_base + p->mem_size)
		return "payload overlaps kernel memory";

	uint64_t pa_of_va_base = p->phys_base - p->virt_base;
	uint64_t rd_src = (linked_end + 4095ull) & ~4095ull;
	uint64_t rd_size = pl_end > rd_src ? pl_end - rd_src : 0;
	const uint64_t split = PUD_MD0_BYTES;
	if (split && ((split & (PAGE_16K - 1)) || split >= rd_size))
		return "bad RAMDisk split";
	uint64_t rd_pa = p->kernel_end + pa_of_va_base;
	uint64_t rd_span = (rd_size + PAGE_16K - 1) & ~(PAGE_16K - 1);
	if ((rd_size & 4095) || (rd_pa & (PAGE_16K - 1)) || !in_ram(rd_pa, rd_span) ||
	    rd_pa < p->phys_base || (rd_size && (rd_src & 7)))
		return "bad RAMDisk range";
	/* Check every destination before writing anything. */
	for (uint32_t i = 0; i < p->nsegs; i++) {
		const struct payload_seg *s = &p->segs[i];
		uint64_t dst = s->vmaddr + pa_of_va_base;
		if (!in_ram(dst, s->vmsize) || dst < p->phys_base || dst + s->vmsize > rd_pa ||
		    s->file_size > s->vmsize || s->file_off > linked_end - pl ||
		    s->file_size > linked_end - pl - s->file_off)
			return "unsafe payload segment";
	}
	uint64_t adt_pa = rd_pa + rd_span;
	if (!p->adt_size || p->adt_size > 65536 || p->adt_off > linked_end - pl ||
	    p->adt_size > linked_end - pl - p->adt_off)
		return "invalid ADT source";
	uint64_t ba_pa = (adt_pa + p->adt_size + PAGE_16K - 1) & ~(PAGE_16K - 1);
	uint64_t top = ba_pa + PAGE_16K;
	if (!in_ram(adt_pa, top - adt_pa) || top + 0x4000000ull > p->phys_base + p->mem_size)
		return "ADT/boot_args outside kernel RAM";

	for (uint32_t i = 0; i < p->nsegs; i++) {
		const struct payload_seg *s = &p->segs[i];
		uint64_t dst = s->vmaddr + pa_of_va_base;
		copy64(dst, pl + s->file_off, s->file_size);
		uint64_t done = (s->file_size + 7) & ~7ull;
		if (s->vmsize > done)
			zero64(dst + done, s->vmsize - done);
	}
	hexline("KERN_END", p->kernel_end + pa_of_va_base);

	/* Patch ios-hyper XNULDRST return slot so early exceptions/panics/checkpoints print on screen */
	uint64_t kern_lo = p->segs[0].vmaddr + pa_of_va_base;
	uint64_t kern_hi = p->kernel_end + pa_of_va_base;
	uint64_t slot_pa = 0;
	for (volatile uint64_t *q = (volatile uint64_t *)(uintptr_t)kern_lo;
	     (uint64_t)(uintptr_t)q <= kern_hi - 32; q++) {
		if (q[0] == 0x545352444C554E58ull) {
			q[1] = (uint64_t)(uintptr_t)&pudding_return_stub;
			q[2] = 0; /* 0 = normal run; exceptions & panics still return here */
			q[3] = pa_of_va_base;
			slot_pa = (uint64_t)(uintptr_t)q;
			break;
		}
	}
	hexline("RETSLOT", slot_pa);

	copy64(adt_pa, pl + p->adt_off, p->adt_size);
	/* IOFindBSDRoot uses ml_static_ptovirt: keep md0 below topOfKernelData. */
	if (rd_size != 0) {
		copy64(rd_pa, rd_src, rd_size);
		zero64(rd_pa + rd_size, rd_span - rd_size);
		unsigned found = 0;
		for (uint64_t i = 0; i + 52 <= p->adt_size; i += 4) {
			volatile unsigned char *a = (volatile unsigned char *)(uintptr_t)(adt_pa + i);
			if (a[0] == 'R' && a[1] == 'A' && a[2] == 'M' && a[3] == 'D' &&
			    a[4] == 'i' && a[5] == 's' && a[6] == 'k' && (a[7] == 0 || (a[7] == '1' && !a[8])) &&
			    a[32] == 16 && a[33] == 0 && a[34] == 0 && a[35] == 0) {
				volatile unsigned char *d = a + 36;
				unsigned disk = a[7] == '1';
				if ((disk && !split) || (found & (1u << disk)))
					return "unexpected RAMDisk property";
				uint64_t v[2] = { rd_pa + (disk ? split : 0), disk ? rd_size - split : (split ? split : rd_size) };
				for (int n = 0; n < 2; n++)
					for (int b = 0; b < 8; b++)
						d[n * 8 + b] = (unsigned char)(v[n] >> (8 * b));
				found |= 1u << disk;
			}
		}
		if (found != (split ? 3u : 1u))
			return "RAMDisk placeholder missing in ADT";
		hexline("RAMDISK", rd_pa);
		hexline("RDSIZE", rd_size);
	}
	zero64(ba_pa, PAGE_16K);
	volatile struct boot_args *ba = (volatile struct boot_args *)(uintptr_t)ba_pa;
	ba->Revision = 2;
	ba->Version = 2;
	ba->virtBase = p->virt_base;
	ba->physBase = p->phys_base;
	ba->memSize = p->mem_size;
	ba->topOfKernelData = top;
	ba->Video.v_baseAddr = FB;
	ba->Video.v_display = verbose ? 0 : 1;	/* 0 = verbose text console on screen, 1 = graphics */
	ba->Video.v_rowBytes = FB_STRIDE;
	ba->Video.v_width = FB_W;
	ba->Video.v_height = FB_H;
	ba->Video.v_depth = 32;
	ba->deviceTreeP = adt_pa - pa_of_va_base;	/* read with the MMU on: a VA */
	ba->deviceTreeLength = (uint32_t)p->adt_size;
	for (int i = 0; i < BOOT_LINE_LENGTH; i++)
		ba->CommandLine[i] = p->cmdline[i];
	ba->memSizeActual = p->mem_size;
	hexline("BOOTARGS", ba_pa);

	uint64_t entry_pa = p->entry_va + pa_of_va_base;
	if (!in_ram(entry_pa, 4))
		return "entry outside kernel RAM";
	hexline("JUMP", entry_pa);
	line("XNU", "flushing dcache & jumping...", GREEN);
	/* Clean & invalidate kernel + ADT + boot_args so instructions/data are visible with MMU off */
	for (uint64_t a = p->phys_base & ~63ull; a < top; a += 64)
		__asm__ volatile("dc civac, %0" :: "r"(a) : "memory");
	/* Disable MMU, D-cache, I-cache before jumping into XNU start (matching ios-hyper jump_to_kernel) */
	__asm__ volatile(
		"msr daifset, #0xf\n"
		"dsb sy\n"
		"mrs x2, sctlr_el1\n"
		"bic x2, x2, #0x1\n"
		"bic x2, x2, #0x4\n"
		"bic x2, x2, #0x1000\n"
		"msr sctlr_el1, x2\n"
		"isb\n"
		"ic iallu\n"
		"dsb sy\n"
		"isb\n"
		"mov x0, %1\n"
		"br %0\n"
		: : "r"(entry_pa), "r"(ba_pa) : "x0", "x2", "memory"
	);
	__builtin_unreachable();
}

void loader_main(uint64_t fdt, uint64_t el, uint64_t load)
{
	(void)fdt;
	row = 2;
	verbose = wants_verbose();
	if (verbose) {
		fill(0, 0, FB_W, FB_H, BG);
	} else {
		fill(0, 0, FB_W, FB_H, BLACK);
		draw_logo();
	}
	line("PUDDING", "loader v2 (Xiaomi 17) - nothing is written to storage", GREEN);
	line("LEVEL", el == 1 ? "EL1" : "NOT EL1", el == 1 ? WHITE : RED);
	hexline("LOADED", load);
	const char *err = el == 1 ? boot() : "XNU needs EL1";
	if (!verbose) {     /* an error is always shown, as text */
		verbose = 1;
		fill(0, 0, FB_W, FB_H, BG);
		line("PUDDING", "loader v2 (Xiaomi 17) - nothing is written to storage", GREEN);
		hexline("LOADED", load);
	}
	line("ERROR", err, RED);
	/* Leave the message up for 60 s, then go back to Android. */
	uint64_t f, t0, t;
	__asm__ volatile("mrs %0, cntfrq_el0" : "=r"(f));
	__asm__ volatile("mrs %0, cntvct_el0" : "=r"(t0));
	do
		__asm__ volatile("mrs %0, cntvct_el0" : "=r"(t));
	while (t - t0 < 60 * f);
	fatal();
}
