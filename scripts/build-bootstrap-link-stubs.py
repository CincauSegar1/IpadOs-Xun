#!/usr/bin/env python3
"""Archive the weak probe hooks the bootstrap pass links against.

Called from build-xnu-4k-baseline.sh, which it patches in: the pass has to link to leave its compile
records behind, and the archives that would normally answer these symbols are gated on BOOTSTRAP=0.
Read that script's module docstring for the whole chain; this one only explains the compile.

Why a separate archive
----------------------
`build/link-stubs/libLinkStubs.a` is linked by the real build, from CONFIG_XNU_EXTRA_LD_ARCHIVES. If
the bootstrap hooks went in there they would also be on the real link line, next to the strong
definitions the kits provide, and the kernel would be linked from a weak stub in a member the linker
had already pulled in. A separate archive that only the bootstrap pass force-loads stays out of the
way.

Why the objects are compiled, not taken from the kits
-----------------------------------------------------
The kits build their own archives with their own flags. This one has to exist before any of them
run, which is the point of the pass it serves.
"""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'build/bootstrap-link-stubs'
SOURCE = ROOT / 'package/BootstrapLinkStubs.c'
ARCHIVE = OUT / 'libBootstrapLinkStubs.a'


def main():
    if not SOURCE.is_file():
        print(f'build-bootstrap-link-stubs: {SOURCE} is missing', file=sys.stderr)
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    obj = OUT / 'BootstrapLinkStubs.o'
    subprocess.run([
        'xcrun', '--sdk', 'iphoneos', 'clang', '-arch', 'arm64', '-mkernel',
        '-miphoneos-version-min=17.0', '-Os', '-Wall', '-Werror',
        '-c', str(SOURCE), '-o', str(obj),
    ], check=True)
    ARCHIVE.unlink(missing_ok=True)
    subprocess.run(['xcrun', 'ar', 'rcs', str(ARCHIVE), str(obj)], check=True)
    print(f'build-bootstrap-link-stubs: {ARCHIVE}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
