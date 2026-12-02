// SPDX-License-Identifier: BSD-2-Clause-Patent
// Probe hooks for the bootstrap pass only.
//
// `unixnu build kernel` runs one pass before anything is archived: it compiles the tree, and the
// only thing kept from that pass is the compile records and the generated headers. The archives
// that answer the probe hooks - ShengPlatformPower, VerifiedRootProbe, RamBlock, XNU source
// corecrypto - are force-loaded through LD_KERNEL_ARCHIVES, which build-xnu-4k-baseline.sh fills in
// only when BOOTSTRAP=0, so on that first pass every one of these names is undefined and the link
// stops. There is nothing to skip: the pass has to link to leave its records behind.
//
// So it links against this archive instead. Definitions are weak, matching the stubs the kits
// already carry, so the real archive still wins in the build that follows: the linker takes a
// strong definition over a weak one from the same link, and after the archives exist this file is
// not on the command line at all.
//
// Signatures are copied verbatim from the callers. A drift here fails the bootstrap pass loudly,
// which is the wanted outcome - a wrong signature would link a stub that never matches a call.
#include <stdint.h>
#include <stddef.h>

// <sys/types.h> is not available to a freestanding kernel stub; dev_t is __darwin_dev_t, int32_t.
typedef int32_t xun_dev_t;

// pexpert/gop_legacy_display, linked by build-gop-legacy-display.py.
void native_legacy_display_probe(void);
void native_legacy_display_late_probe(void);

// drivers/ShengPlatformPower, linked by build-platform-power.py.
void sheng_pmgr_run(void);

// drivers/VerifiedRootProbe, linked by build-link-stubs.py.
void native_verified_root_probe(void);

// drivers/XunEmmc NativeEmmc: the block-level answers the offline root path asks for.
int native_verified_block_root_authorized(xun_dev_t device);
int native_verified_block_manifest_sha384(xun_dev_t device, const char *uuid, uint8_t digest[48]);
int native_verified_block_volume_device(const char *uuid, xun_dev_t *device, char *path,
                                        size_t size);

// drivers/RamBlock, linked by build-link-stubs.py.
int native_ram_block_volume_seed(const char *uuid, xun_dev_t *device, char *path, size_t path_size,
                                 uint64_t *base, uint64_t *size, uint8_t digest[32]);
int native_ram_block_gpu_addon(const uint8_t **addon, uint64_t *bytes);

__attribute__((weak)) void native_legacy_display_probe(void) {}
__attribute__((weak)) void native_legacy_display_late_probe(void) {}
__attribute__((weak)) void sheng_pmgr_run(void) {}
__attribute__((weak)) void native_verified_root_probe(void) {}

// Returning 0 is the same answer the kits give: no verified provider behind these, so the caller
// takes its "nothing verified" branch. Nothing here reports a volume, a digest or a size that the
// hardware did not produce.
__attribute__((weak)) int native_verified_block_root_authorized(xun_dev_t device)
{
	(void)device;
	return 0;
}

__attribute__((weak)) int native_verified_block_manifest_sha384(xun_dev_t device, const char *uuid,
                                                                uint8_t digest[48])
{
	(void)device;
	(void)uuid;
	(void)digest;
	return 0;
}

__attribute__((weak)) int native_verified_block_volume_device(const char *uuid, xun_dev_t *device,
                                                              char *path, size_t size)
{
	(void)uuid;
	(void)device;
	(void)path;
	(void)size;
	return 0;
}

__attribute__((weak)) int native_ram_block_volume_seed(const char *uuid, xun_dev_t *device,
                                                       char *path, size_t path_size, uint64_t *base,
                                                       uint64_t *size, uint8_t digest[32])
{
	(void)uuid;
	(void)device;
	(void)path;
	(void)path_size;
	(void)base;
	(void)size;
	(void)digest;
	return 0;
}

__attribute__((weak)) int native_ram_block_gpu_addon(const uint8_t **addon, uint64_t *bytes)
{
	(void)addon;
	(void)bytes;
	return 0;
}
