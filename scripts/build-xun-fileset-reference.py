#!/usr/bin/env python3
"""Build the RELEASE reference kernel [kernel.prelink] uses as --fileset-reference.

This is a thin guard in front of UniXNU's scripts/build-fileset-release-reference.py. It exists
because of one failure mode that the upstream script reports badly: it copies .cache/xnu-work and
compiles, so when that tree is not the patched one the first symptom is a compiler error deep
inside osfmk/arm64/status.c:

    error: call to undeclared function 'MANIPULATE_SIGNED_USER_THREAD_STATE'
    error: call to undeclared function 'pmap_sign_user_ptr'

Both symbols live behind #if HAS_APPLE_PAC. On a non-Apple ARMv8.3 CPU nothing defines that macro
from the source: the board's native-pac-keys patch adds it to pexpert/pexpert/arm64/BCM2837.h, and
osfmk/arm64/status.c calls the symbols unconditionally under __has_feature(ptrauth_calls), which is
true for every arm64e build. So that error does not mean the code is wrong - it means the tree is
unpatched, and the message below says so instead of leaving 30k lines of log to read.

Usage is the upstream one; every argument is forwarded unchanged.
"""
import subprocess
import sys
from pathlib import Path

# What has to be true of the tree the reference is compiled from.
REQUIRED = (
    # native-pac-keys.patch: has to be there, or arm64e does not compile at all.
    ('pexpert/pexpert/arm64/BCM2837.h', '#define HAS_APPLE_PAC'),
    # The board patches that make a non-Apple platform compile: if these are missing the tree is
    # not merely stale, it is the wrong series.
    ('osfmk/arm64/pac_asm.h', 'HAS_NATIVE_PAC'),
)

# The upstream script copies `mach.release.bcm2837.unstripped` out of the object directory, but the
# linker writes `mach.release.bcm2837.unstripped.noctf`; the name without the suffix only appears
# after makedefs/MakeInc.kernel merges the CTF back in (KERNEL_FILE_NAME.unstripped: KERNEL_FILE_NAME
# .ctf KERNEL_FILE_NAME.unstripped.noctf). This board builds without ctfmerge, so the plain name is
# never created and the copy raises FileNotFoundError after a link that actually succeeded:
#
#     FileNotFoundError: ... /RELEASE_ARM64_BCM2837/mach.release.bcm2837.unstripped
#
# Fall back to the file the linker did write. The prelink step reads the layout of this kernel, and
# CTF changes section contents, not the segment geometry it is read for.
UNSTRIPPED_OLD = """    built = output / f'{mode}-obj/RELEASE_ARM64_BCM2837/mach.release.bcm2837.unstripped'
"""

UNSTRIPPED_NEW = """    built = output / f'{mode}-obj/RELEASE_ARM64_BCM2837/mach.release.bcm2837.unstripped'
    if not built.is_file():
        # IpadOS-Xun: this board links without ctfmerge, so only the .noctf form exists.
        built = built.with_name(built.name + '.noctf')
"""


def patch_unstripped_copy(path):
    """Teach the upstream script that the linked kernel may only exist as .unstripped.noctf.

    Idempotent: a file that already carries the fallback is left alone.
    """
    text = path.read_text()
    if UNSTRIPPED_NEW in text:
        return
    if UNSTRIPPED_OLD not in text:
        raise SystemExit(
            f'{path} no longer copies mach.release.bcm2837.unstripped the way this guard expects;\n'
            're-read scripts/build-xun-fileset-reference.py before trusting the reference build.')
    path.write_text(text.replace(UNSTRIPPED_OLD, UNSTRIPPED_NEW, 1))
    print(f'build-xun-fileset-reference: .noctf fallback patched in {path}')


def main():
    args = sys.argv[1:]
    tree = Path('.')
    for index, value in enumerate(args):
        if value == '--tree' and index + 1 < len(args):
            tree = Path(args[index + 1])
        elif value.startswith('--tree='):
            tree = Path(value.partition('=')[2])
    tree = tree.resolve()

    work = tree / '.cache/xnu-work'
    if not work.is_dir():
        raise SystemExit(f'{work} does not exist; the kernel step prepares it before building archives')

    problems = []
    for name, needle in REQUIRED:
        path = work / name
        if not path.is_file():
            problems.append(f'{name}: missing from {work}')
        elif needle not in path.read_text():
            problems.append(f'{name}: no {needle!r}')
    if problems:
        raise SystemExit(
            'the XNU tree the reference is compiled from is not the patched one:\n  '
            + '\n  '.join(problems)
            + '\nThe arch/os/device series is applied by scripts/unixnu/patches.py into '
            f'{work}. Either the series is missing native-pac-keys.patch or that directory was '
            'replaced after it was patched. Re-run the kernel step; do not "fix" status.c.')

    upstream = tree / 'scripts/build-fileset-release-reference.py'
    if not upstream.is_file():
        raise SystemExit(f'{upstream} is missing; the UniXNU checkout is incomplete')
    patch_unstripped_copy(upstream)
    return subprocess.run([sys.executable, str(upstream), *args], cwd=tree).returncode


if __name__ == '__main__':
    sys.exit(main())
