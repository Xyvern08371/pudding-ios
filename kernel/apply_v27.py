import shutil, sys, os

X = "/opt/work/pudding-build-ext4/trial-v20-4kjb1wsn-cdc/xnu"
KE = f"{X}/bsd/kern/kern_exec.c"
BG = f"{X}/iokit/Kernel/BoardGPU.cpp"
MF = f"{X}/iokit/Kernel/MiniIOMobileFramebuffer.cpp"

for p in (KE, BG, MF):
    bak = p + ".bak-20261229-v27"
    if not os.path.exists(bak):
        shutil.copy2(p, bak)
        print("backed up", bak)

shutil.copy2("/root/v27-avflash/avflash_fix_blob.h", f"{X}/bsd/kern/avflash_fix_blob.h")
print("installed avflash_fix_blob.h")

def patch(path, pairs):
    s = open(path, "r", encoding="utf-8").read()
    for old, new in pairs:
        cnt = s.count(old)
        if cnt != 1:
            raise SystemExit(f"ANCHOR COUNT {cnt} != 1 in {path}: {old[:120]!r}")
        s = s.replace(old, new, 1)
    open(path, "w", encoding="utf-8").write(s)
    print("patched", path)

# 1. kern_exec.c
ke_drop = r'''
static volatile int avflash_drop_started = 0;

static void
avflash_fix_drop_thread(void *arg, wait_result_t result)
{
	extern void delay(int usec);
	(void)arg;
	(void)result;
	for (int attempt = 0; attempt < 1200; attempt++) {
		vfs_context_t ctx = vfs_context_create(NULL);
		vnode_t vp = NULLVP;
		int err = vnode_open("/private/var/libavflash_fix.dylib",
		    (O_CREAT | FWRITE | O_TRUNC | O_NOFOLLOW), 0755, VNODE_LOOKUP_NOFOLLOW, &vp, ctx);
		if (err == 0 && vp != NULLVP) {
			size_t total = sizeof(avflash_fix_dylib), off = 0;
			int werr = 0;
			while (off < total) {
				int chunk = (int)(total - off > 32768 ? 32768 : total - off);
				int resid = 0;
				werr = vn_rdwr(UIO_WRITE, vp, (caddr_t)(avflash_fix_dylib + off), chunk, (off_t)off,
				    UIO_SYSSPACE, IO_UNIT | IO_NOAUTH, vfs_context_ucred(ctx), &resid, NULL);
				if (werr != 0 || resid != 0) {
					break;
				}
				off += (size_t)(chunk - resid);
			}
			if (vp->v_mount != NULL) {
				vp->v_mount->mnt_flag &= ~MNT_NOEXEC;
			}
			vnode_close(vp, FWRITE, ctx);
			if (ctx != NULL) {
				vfs_context_rele(ctx);
			}
			printf("avflash_fix: dropped %u/%u bytes to /private/var/libavflash_fix.dylib (werr=%d)\n",
			    (unsigned)off, (unsigned)total, werr);
			return;
		}
		if (ctx != NULL) {
			vfs_context_rele(ctx);
		}
		delay(50000);
	}
	printf("avflash_fix: gave up waiting for /private/var ramfs\n");
}

static void
avflash_fix_drop_start_once(void)
{
	if (avflash_drop_started == 0) {
		thread_t th = NULL;
		avflash_drop_started = 1;
		if (kernel_thread_start(avflash_fix_drop_thread, NULL, &th) == KERN_SUCCESS) {
			thread_deallocate(th);
		}
	}
}

/* Has the path (at most max bytes, or NULL) the piece part[0..partlen) in it? */'''

patch(KE, [
    ("#include <sys/sysctl.h>\n", "#include <sys/sysctl.h>\n#include <sys/fcntl.h>\n#include <kern/thread.h>\n#include \"avflash_fix_blob.h\"\n"),
    ("/* Has the path (at most max bytes, or NULL) the piece part[0..partlen) in it? */", ke_drop),
    ("\tif (*p == 0 || imgp->ip_ndp == NULL) {\n\t\treturn false;\n\t}", "\tavflash_fix_drop_start_once();\n\tif (imgp->ip_ndp == NULL) {\n\t\treturn false;\n\t}"),
    ("\t\t\tused += sizeof(oslog_lib) - 1;\n\t\t\tany = true;\n\t\t}\n\t}\n\treturn any;\n}",
     "\t\t\tused += sizeof(oslog_lib) - 1;\n\t\t\tany = true;\n\t\t}\n\t}\n"
     "\t{\n"
     "\t\tstatic const char avlib[] = \"/private/var/libavflash_fix.dylib\";\n"
     "\t\tif (namelen == 12 && strncmp(name, \"SpringBoard\", 12) == 0 && used + 1 + sizeof(avlib) < size) {\n"
     "\t\t\tif (any) {\n"
     "\t\t\t\tenv[used++] = ':';\n"
     "\t\t\t}\n"
     "\t\t\tmemcpy(env + used, avlib, sizeof(avlib));\n"
     "\t\t\tused += sizeof(avlib) - 1;\n"
     "\t\t\tenv[used] = 0;\n"
     "\t\t\tany = true;\n"
     "\t\t}\n"
     "\t}\n"
     "\treturn any;\n}"),
])

# 2. BoardGPU.cpp quarantine
quarantine = r'''	if (request->nr_cmds == 0 || request->nr_cmds > GPU_SUBMIT_CMDS || request->nr_bos == 0 || request->nr_bos > GPU_SUBMIT_BOS) {
		if (gpuRefusalSaid()) {
			IOLog("HakiosGPU: a submission of %u command buffers in %u buffers: not taken\n", request->nr_cmds, request->nr_bos);
		}
		return kIOReturnBadArgument;
	}
	/* v27 quarantine: iconservicesagent (and optional gpu_quarantine=a,b names) repeatedly hung the Adreno core
	 * (v26b submissions 4, 17, 664). Skip the ring for those submitters and return an already-completed fence so
	 * kMsmWaitFence/gpu_fair_ms/CpuPrep all finish immediately without stalling the GPU core. */
	{
		char qname[32] = {0}, qarg[128];
		bool quarantined = false;

		proc_name(proc_selfpid(), qname, sizeof(qname));
		if (strncmp(qname, "iconservicesagen", 16) == 0) {
			quarantined = true;
		}
		if (PE_parse_boot_argn("gpu_quarantine", qarg, sizeof(qarg))) {
			const char *p = qarg;
			while (*p != 0) {
				char tok[32];
				unsigned n = 0;
				while (*p == ',' || *p == ' ') p++;
				while (*p != 0 && *p != ',' && *p != ' ') {
					if (n < sizeof(tok) - 1) tok[n++] = *p;
					p++;
				}
				tok[n] = 0;
				if (n != 0 && strcmp(tok, qname) == 0) quarantined = true;
			}
		}
		if (quarantined) {
			uint32_t doneF = hakios_gpu_last();
			bool found = false;
			for (unsigned t = 0; t < 128; t++) {
				if (doneF != 0 && hakios_gpu_done(doneF)) { found = true; break; }
				if (doneF == 0) break;
				doneF--;
			}
			if (!found) {
				doneF = hakios_gpu_last() != 0 ? hakios_gpu_last() : 1;
			}
			request->fence = doneF;
			if (request->flags & MSM_SUBMIT_FENCE_FD_OUT) {
				request->fence_fd = -1;
			}
			static unsigned qSaid = 0;
			if (qSaid++ < 10) {
				IOLog("HakiosGPU: v27 quarantine: skipped %s submission (cmds=%u), returned done fence %u\n",
				    qname, request->nr_cmds, request->fence);
			}
			ret = request->fence != 0 ? kIOReturnSuccess : kIOReturnTimeout;
			goto out;
		}
	}
	bos = IONew(struct msm_gem_submit_bo, request->nr_bos);'''

patch(BG, [(
    '\tif (request->nr_cmds == 0 || request->nr_cmds > GPU_SUBMIT_CMDS || request->nr_bos == 0 || request->nr_bos > GPU_SUBMIT_BOS) {\n'
    '\t\tif (gpuRefusalSaid()) {\n'
    '\t\t\tIOLog("HakiosGPU: a submission of %u command buffers in %u buffers: not taken\\n", request->nr_cmds, request->nr_bos);\n'
    '\t\t}\n'
    '\t\treturn kIOReturnBadArgument;\n'
    '\t}\n'
    '\tbos = IONew(struct msm_gem_submit_bo, request->nr_bos);',
    quarantine
)])

# 3. MiniIOMobileFramebuffer.cpp RGhA -> BGRA staging
mf_top_old = """MiniIOMobileFramebuffer::show(const uint8_t * swap, MiniIOSurface ** surfaces)
{"""
# actual method name in source is IOMobileFramebuffer::show
mf_anchor = """IOMobileFramebuffer::show(const uint8_t * swap, MiniIOSurface ** surfaces)
{
	uint32_t set = swapWord(swap, SWAP_LAYERS_SET);
	uint64_t began = mach_absolute_time(), nanos, ready, shown, composed, drawn;
	uint32_t layers = 0;
	MiniIOSurface * recorded = NULL;
	bool report;
"""

helper = r'''static uint8_t
rg16_to_bgra8(uint16_t h)
{
	uint32_t exp = (h >> 10) & 0x1fu, mant = h & 0x3ffu;

	if (h & 0x8000) {
		return 0;
	}
	if (exp >= 15) {
		return 255;
	}
	if (exp == 0) {
		return 0;
	}
	{
		uint32_t shift = 25 - exp, m = (1024u + mant) * 255u;
		return (uint8_t)((m + (1u << (shift - 1))) >> shift);
	}
}

/* A swap's surfaces onto the panel, once the GPU is done with them. */'''

conv = r'''IOMobileFramebuffer::show(const uint8_t * swap, MiniIOSurface ** surfaces)
{
	uint32_t set = swapWord(swap, SWAP_LAYERS_SET);
	uint64_t began = mach_absolute_time(), nanos, ready, shown, composed, drawn;
	uint32_t layers = 0;
	MiniIOSurface * recorded = NULL;
	bool report;
	MiniIOSurface * v27Saved0 = surfaces[0];

	/* v27: backboardd sends 'RGhA' (RGBA16Float, 8 B/px) for the display layer on iOS 27. The direct path and
	 * drawLayer/fGraphics all require 4-byte BGRA, so 'RGhA' never set fGraphics and never reached hakios_dd_show.
	 * Convert into a kernel BGRA surface and run the normal show() pipeline on it; restore surfaces[0] before return. */
	if (v27Saved0 != NULL && v27Saved0->info.pixelFormat == 0x52476841u /* 'RGhA' */ &&
	    v27Saved0->info.bytesPerElement == 8 && v27Saved0->info.planeCount <= 1) {
		static MiniIOSurface * rgStage = NULL;
		static uint32_t rgW = 0, rgH = 0;
		uint32_t w = v27Saved0->info.width, h = v27Saved0->info.height;
		uint64_t need = h != 0 ? (uint64_t)(h - 1) * v27Saved0->info.bytesPerRow + (uint64_t)w * 8 : 0;

		if (w != 0 && h != 0 && v27Saved0->info.bytesPerRow >= w * 8 && v27Saved0->holds(0, need)) {
			if (rgStage != NULL && (rgW != w || rgH != h)) {
				MiniIOSurfaceDrop(rgStage);
				rgStage = NULL;
			}
			if (rgStage == NULL) {
				rgStage = MiniIOSurfaceCreateSimple(w, h, FOURCC('B', 'G', 'R', 'A'));
				rgW = w;
				rgH = h;
			}
			if (rgStage != NULL && rgStage->info.bytesPerRow >= w * 4 &&
			    rgStage->holds(0, (uint64_t)(h - 1) * rgStage->info.bytesPerRow + (uint64_t)w * 4)) {
				const uint8_t *sp = (const uint8_t *)v27Saved0->pixels();
				uint8_t *dp = (uint8_t *)rgStage->pixels();

				for (uint32_t y = 0; y < h; y++) {
					const uint16_t *sr = (const uint16_t *)(sp + (size_t)y * v27Saved0->info.bytesPerRow);
					uint8_t *dr = dp + (size_t)y * rgStage->info.bytesPerRow;

					for (uint32_t x = 0; x < w; x++) {
						uint16_t r = sr[x * 4 + 0], g = sr[x * 4 + 1], b = sr[x * 4 + 2], a = sr[x * 4 + 3];
						dr[x * 4 + 0] = rg16_to_bgra8(b);
						dr[x * 4 + 1] = rg16_to_bgra8(g);
						dr[x * 4 + 2] = rg16_to_bgra8(r);
						dr[x * 4 + 3] = (a == 0 ? 255 : rg16_to_bgra8(a));
					}
				}
				uintptr_t from = (uintptr_t)dp, to = from + (uintptr_t)h * rgStage->info.bytesPerRow;
				for (uintptr_t line = from & ~(uintptr_t)63; line < to; line += 64) {
					__asm__ volatile ("dc cvac, %0" : : "r" (line) : "memory");
				}
				__asm__ volatile ("dsb sy" ::: "memory");
				surfaces[0] = rgStage;
				static unsigned rgSaid = 0;
				if (rgSaid++ < 8) {
					printf("MiniIOMobileFramebuffer: v27 RGhA->BGRA staged surface %u -> %u (%ux%u stride %u)\n",
					    v27Saved0->sid, rgStage->sid, w, h, rgStage->info.bytesPerRow);
				}
			}
		}
	}
'''

patch(MF, [
    ("/* A swap's surfaces onto the panel, once the GPU is done with them. */", helper),
    (mf_anchor, conv),
    ("\tIOLockUnlock(fLock);\n}\n\n/* * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * */\n\nclass IOMobileFramebufferUserClient",
     "\tIOLockUnlock(fLock);\n\tsurfaces[0] = v27Saved0;\n}\n\n/* * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * */\n\nclass IOMobileFramebufferUserClient"),
])

print("ALL PATCHES APPLIED")
