// The same code the bootstrap pass links. scripts/build-bootstrap-link-stubs.py carries this
// text so the tree can build it without reaching into this repository; that script is the
// authoritative copy. Kept here so a reader coming from the device side finds it.
#include <stdint.h>
#include <stddef.h>

// <sys/types.h> is not available to a freestanding kernel stub; dev_t is __darwin_dev_t, int32_t.
typedef int32_t xun_dev_t;

// Opaque here on purpose: the only use is to hand the pointer straight back to its caller, and
// spelling the real struct would mean pulling mach/kmod.h into a stub that includes nothing else.
struct kmod_info;

void native_legacy_display_probe(void);
void native_legacy_display_late_probe(void);
void sheng_pmgr_run(void);
void native_source_storage_start(void);
void native_verified_root_probe(void);
struct kmod_info *source_corecrypto14_original(void);
int source_corecrypto14_start_once(struct kmod_info *module, void *data);
int native_verified_block_root_authorized(xun_dev_t device);
int native_verified_block_manifest_sha384(xun_dev_t device, const char *uuid, uint8_t digest[48]);
int native_verified_block_volume_device(const char *uuid, xun_dev_t *device, char *path,
                                        size_t size);
int native_ram_block_volume_seed(const char *uuid, xun_dev_t *device, char *path, size_t path_size,
                                 uint64_t *base, uint64_t *size, uint8_t digest[32]);
int native_ram_block_gpu_addon(const uint8_t **addon, uint64_t *bytes);

__attribute__((weak)) void native_legacy_display_probe(void) {}
__attribute__((weak)) void native_legacy_display_late_probe(void) {}
__attribute__((weak)) void sheng_pmgr_run(void) {}
__attribute__((weak)) void native_source_storage_start(void) {}
__attribute__((weak)) void native_verified_root_probe(void) {}

// Both stubs answer "no original corecrypto in the boot collection", which is the state the pass
// this archive exists for is in: it links no crypto archive at all, so OSKext's start of
// com.apple.kec.corecrypto must find nothing to delegate to.
__attribute__((weak)) struct kmod_info *source_corecrypto14_original(void)
{
	return 0;
}

__attribute__((weak)) int source_corecrypto14_start_once(struct kmod_info *module, void *data)
{
	(void)module;
	(void)data;
	return 1;   // KERN_FAILURE, from mach/kern_return.h
}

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
