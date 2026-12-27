/* Included in sweet_ufs.c in the diagnostic trial. Based on data-a-live 0114.
 * Only this entry is exposed to IOFindBSDRoot; no queue or link changes. */
void pudding_ufs_probe(void);
static inline uint32_t
pudding_read(vm_offset_t base, unsigned off)
{
	return *(volatile const uint32_t *)(base + off);
}

void
pudding_ufs_probe(void)
{
	uint32_t probe = 0;
	if (!PE_parse_boot_argn("pudufs", &probe, sizeof(probe)) || probe != 1) {
		return;
	}
	printf("PUD UFS v4 no DMA\n");
	vm_offset_t smmu = ml_io_map(0x15000000, 0x100000);
	if (!smmu) { printf("PUD SMMU map failed\n"); return; }
	uint32_t cr = pudding_read(smmu, 0), id = pudding_read(smmu, 0x20);
	printf("PUD CR0=%08x\n", cr);
	printf("PUD ID0=%08x\n", id);
	/* ARM SMMUv2: standard stream matching only. EXIDENABLE is sCR0[3]. */
	if (id && id != UINT32_MAX && cr != UINT32_MAX && (id & (1u << 27)) &&
	    !(cr & (1u << 3)) && (id & 0xff)) {
		unsigned matches = 0, exact_cb0 = 0;
		printf("PUD SID60 groups=%u\n", id & 0xff);
		for (unsigned i = 0; i < (id & 0xff); ++i) {
			uint32_t smr = pudding_read(smmu, 0x800 + 4 * i);
			if (smr == UINT32_MAX) {
				printf("PUD SID60 bad SMR%u\n", i);
				return;
			}
			if ((smr >> 31) && !((smr ^ 0x60) & 0x7fff & ~(smr >> 16))) {
				if (++matches <= 2) {
					uint32_t route = pudding_read(smmu, 0xc00 + 4 * i);
					exact_cb0 = (i == 0 && smr == 0x80000060u && route == 0);
					printf("PUD SMR%u=%08x\n", i, smr);
					printf("PUD S2CR%u=%08x\n", i, route);
				}
			}
		}
		printf("PUD SID60 matches=%u\n", matches);
		/* Only sample the exact v3 route and the known 4K page geometry.
		 * ID1.NUMPageNdxb=6 puts CB0 at 2^(6+1) * 4096 = 0x80000. */
		if (matches == 1 && exact_cb0 && id == 0x4c017e74 && cr == 0x00210406 &&
		    pudding_read(smmu, 0x24) == 0x60000051) {
			printf("PUD CBAR0=%08x\n", pudding_read(smmu, 0x1000));
			printf("PUD CBA2R0=%08x\n", pudding_read(smmu, 0x1800));
			printf("PUD CB0 SCTLR=%08x\n", pudding_read(smmu, 0x80000));
			printf("PUD CB0 TCR=%08x\n", pudding_read(smmu, 0x80030));
		} else {
			printf("PUD CB0 skipped\n");
		}
	} else {
		printf("PUD SID60 skipped\n");
	}
	printf("PUD UFS reading HC\n");
	vm_offset_t hc = ml_io_map(0x01d84000, 0x3000);
	if (!hc) { printf("PUD UFS map failed\n"); return; }
	printf("PUD UFS CAP=%08x VER=%08x HCS=%08x HCE=%08x\n",
	    pudding_read(hc, REG_CAP), pudding_read(hc, 8), pudding_read(hc, REG_HCS), pudding_read(hc, REG_HCE));
	printf("PUD UFS MEM_CFG=%08x IS=%08x IE=%08x\n",
	    pudding_read(hc, 0x300), pudding_read(hc, REG_IS), pudding_read(hc, REG_IE));
	printf("PUD UFS DBR=%08x RSR=%08x AHIT=%08x MCQ=%08x\n",
	    pudding_read(hc, REG_UTRLDBR), pudding_read(hc, REG_UTRLRSR), pudding_read(hc, 0x18), pudding_read(hc, 0x380));
	printf("PUD UFS snapshot done, continuing root lookup\n");
}
