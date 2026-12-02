#!/usr/bin/env python3
"""Make the first XNU pass able to link.

What the first pass is, and why it cannot link as shipped
---------------------------------------------------------
`unixnu build kernel` runs `build-xnu-4k-baseline.sh` once before anything is archived and calls it
the bootstrap pass, because the archive builders read the compile records (`.o.json`, `.cpo.json`)
and the generated headers that only a compile of the tree produces:

    unixnu/kernel.py
    subprocess_env = {**env, 'XNU_BOOT_PROGRESS': '0', 'XNU_BOOTSTRAP': '1'}
    run(['bash', script], cwd=ctx.tree, env=subprocess_env,
        log_file=ctx.logs / 'kernel-bootstrap.log')

A failure there is tolerated, but only if the record already exists:

    except Error:
        if not record.is_file() or not any((framework / directory / 'kern/clock.h').is_file()
                                          for directory in ('Headers', 'PrivateHeaders')):
            raise

The pass cannot succeed on this board. Its link is fed by KERNEL_EXTRA_ARCHIVES, and every archive
block in the build script is inside `if [ "$BOOTSTRAP" = 0 ]`:

    if [ "${XNU_SOURCE_CORECRYPTO14:-0}" = 1 ] && [ "$BOOTSTRAP" = 0 ]; then
      CRYPTO_ARCHIVE=$ROOT/build/corecrypto-2023/libcorecrypto_kernel_noasm-namespaced.a
      ...
      EXTRA_MAKE_ARGS+=("LD_KERNEL_ARCHIVES=$KERNEL_EXTRA_ARCHIVES")

while the kernel compiles against headers that declare the hooks those archives answer. So the link
stops with every probe symbol undefined, the record is not written, and the driver raises - which is
what CI showed for several runs.

What this does instead of skipping the link
-------------------------------------------
The earlier version of this script removed the link prerequisite from `do_build_all` under
BOOTSTRAP=1 so the objects still landed. That is not enough, and worse than not enough: the driver
tolerates a bootstrap pass that produced the record and an unusable kernel, so every archive after
it is built and then the real pass links - and fails - against a link line the driver never reaches
a second time through its retry path.

The link has to succeed, so it is given an archive to succeed against:

1. `package/BootstrapLinkStubs.c` is compiled and archived as
   `build/bootstrap-link-stubs/libBootstrapLinkStubs.a`. Every hook it defines is weak, the same
   way the kits define theirs.
2. `scripts/build-xnu-4k-baseline.sh` is patched to build that archive and to append it to
   LD_KERNEL_ARCHIVES **only** when BOOTSTRAP=1.

The real build is untouched: after the first pass the archives exist, BOOTSTRAP is 0, the stub
archive is not on the link line, and the strong definitions in the kits are what the kernel gets.

Where the tree is, and why this runs itself twice
--------------------------------------------------
The build script exists at the UniXNU root, so it can be patched from CI. The XNU tree does not:
`unixnu/patches.py` clones `.cache/xnu-work` inside `unixnu build kernel`, after every CI step has
run. The build-script edit therefore also inserts a call to this script immediately after the clone,
so the makefile is patched as soon as there is one to patch. That is idempotent.

There are two copies of the build script, and the tree's is the one that runs.
`tree.assemble()` (`unixnu/tree.py`, `_copy_scripts`) copies `{unixnu}/scripts/` into
`out/<device>/<os>/<device>/tree/scripts/`, and `unixnu build kernel` executes that copy. An earlier
version patched only the checkout at the root, so the executed script was never edited and the hook
never existed. Both copies are patched here, which is why CI runs `unixnu tree` before calling this.

When this can go away
---------------------
When the build script stops gating the archives on BOOTSTRAP, or the driver stops needing a linked
kernel to write its record. Until then this is a patch on someone else's tree, and it says so.
"""
from pathlib import Path
import sys

MAKE_MARKER = '# --- IpadOS-Xun: link the bootstrap pass against the stub archive ---'

# The bootstrap pass links now, so the makefile needs nothing beyond a marker explaining why it looks
# untouched. The marker is what makes the edit recognisable and keeps reruns cheap.
MAKE_OLD = """do_build_all:: do_build_kernel

.PHONY: do_build_kernel
"""

MAKE_NEW = MAKE_MARKER + """
# Nothing to change here: the pass links, and what it links against is a -Wl,-force_load of
# build/bootstrap-link-stubs/libBootstrapLinkStubs.a that build-xnu-4k-baseline.sh appends to
# LD_KERNEL_ARCHIVES when BOOTSTRAP=1. See scripts/apply-bootstrap-link-skip.py.
.PHONY: do_build_kernel
"""

SCRIPT_MARKER = '# --- IpadOS-Xun: give the bootstrap pass an archive to link against ---'

# The archive blocks all live under one guard, so the stub archive is injected at its end - right
# before the make line that consumes EXTRA_MAKE_ARGS.
SCRIPT_OLD = """  KERNEL_EXTRA_ARCHIVES="$KERNEL_EXTRA_ARCHIVES ${XNU_EXTRA_LD_ARCHIVES:-}"
  EXTRA_MAKE_ARGS+=("LD_KERNEL_ARCHIVES=$KERNEL_EXTRA_ARCHIVES")
  EXTRA_MAKE_ARGS+=("XNU_EXTERNAL_KERNEL_ARCHIVES=$KERNEL_ARCHIVE_DEPENDENCIES")
fi
"""

SCRIPT_NEW = """  KERNEL_EXTRA_ARCHIVES="$KERNEL_EXTRA_ARCHIVES ${XNU_EXTRA_LD_ARCHIVES:-}"
  EXTRA_MAKE_ARGS+=("LD_KERNEL_ARCHIVES=$KERNEL_EXTRA_ARCHIVES")
  EXTRA_MAKE_ARGS+=("XNU_EXTERNAL_KERNEL_ARCHIVES=$KERNEL_ARCHIVE_DEPENDENCIES")
fi
""" + SCRIPT_MARKER + """
# The bootstrap pass links against stubs. Every archive above sits inside `if [ "$BOOTSTRAP" = 0 ]`,
# but the kernel compiles against headers that declare the hooks those archives answer, so without
# this its link has nothing to resolve them with. It cannot simply be skipped: the compile records
# and the kernel the driver keeps from this pass only exist if it links.
#
# The force_load goes on its own make invocation rather than into EXTRA_MAKE_ARGS, because the block
# above is the BOOTSTRAP=0 block: LD_KERNEL_ARCHIVES set there is never the one this pass uses.
if [ "$BOOTSTRAP" = 1 ] && [ -f "$ROOT/build/bootstrap-link-stubs/libBootstrapLinkStubs.a" ]; then
  CFLAGS_EXTRA="$EXTRA_CFLAGS" "${EXTRA_MAKE_ARGS[@]}" \\
    ${XNU_HOST_MAKE_ARGS[@]+"${XNU_HOST_MAKE_ARGS[@]}"} \\
    LD_KERNEL_ARCHIVES="-Wl,-force_load,$ROOT/build/bootstrap-link-stubs/libBootstrapLinkStubs.a" \\
    BOOTSTRAP="$BOOTSTRAP" OBJROOT="$ROOT/build/xnu/ios-obj" SYMROOT="$ROOT/build/xnu/ios-sym" DSTROOT="$ROOT/build/xnu/ios-dst"
fi
"""

BUILD_MARKER = '# --- IpadOS-Xun: build the bootstrap stub archive ---'

# Building the archive next to the trees it stubs keeps it out of every other step: the archive
# builders run after this pass, and none of them look for it.
BUILD_OLD = 'cd "$ROOT"\n'
BUILD_NEW = 'cd "$ROOT"\n' + BUILD_MARKER + """
# package/BootstrapLinkStubs.c holds the weak hooks the bootstrap pass needs; see the note on the
# LD_KERNEL_ARCHIVES block below. Compiled here rather than in the device repository because it has
# to exist before the first make, which is the first thing this script does with the tree.
python3 scripts/build-bootstrap-link-stubs.py
"""

BOOTSTRAP_ASSIGNMENT = 'BOOTSTRAP=${XNU_BOOTSTRAP:-0}'

# The clone block ends with `fi` on its own line, and the hook has to sit *after* it: the clone is
# what creates .cache/xnu-work, so a hook placed before it always reports "XNU tree not created yet".
CLONE_BLOCK = ('if [ ! -d .cache/xnu-work/.git ]; then\n'
               '  git clone --shared refer/xnu .cache/xnu-work\n'
               'fi\n')
HOOK_MARKER = '# --- IpadOS-Xun: patch the XNU tree now that it exists ---'

HOOK_NEW = (
    CLONE_BLOCK +
    HOOK_MARKER + '\n'
    '# Patches makedefs/MakeInc.kernel (a marker, since the pass links now) and leaves the record of\n'
    '# having done so. Idempotent.\n'
    '# The echo goes to stderr: this runs inside `unixnu build kernel`, whose stdout is a log file\n'
    '# only the last thirty lines of which are replayed, so a stdout note here is never seen.\n'
    '# The script runs under set -u and BOOTSTRAP is assigned further down, so both names take a\n'
    '# default rather than an expansion.\n'
    'echo "build-xnu-4k-baseline: hook ran; XNU_BOOTSTRAP=${XNU_BOOTSTRAP:-unset} '
    'IPADOS_XUN_BOOTSTRAP_FIX=${IPADOS_XUN_BOOTSTRAP_FIX:-unset}" >&2\n'
    'if [ -n "${IPADOS_XUN_BOOTSTRAP_FIX:-}" ]; then\n'
    '  python3 "$IPADOS_XUN_BOOTSTRAP_FIX" "$ROOT" >&2 || exit 1\n'
    'fi\n'
    ''
)


def find_xnu_tree(start):
    """Return the XNU source tree that carries makedefs/MakeInc.kernel.

    The tree is `{unixnu}/.cache/xnu-work`, a clone the framework makes just before it compiles.
    Nothing is created here: if it does not exist yet the caller is simply running too early, and
    saying so is better than patching a directory that is about to be replaced by a fresh clone.
    """
    start = start.resolve()
    for candidate in (start, start / '.cache/xnu-work'):
        if (candidate / 'makedefs/MakeInc.kernel').is_file():
            return candidate
    for pattern in ('out/*/tree', 'out/feeds/xnu-*'):
        for candidate in sorted(start.glob(pattern)):
            if (candidate / 'makedefs/MakeInc.kernel').is_file():
                return candidate
    return None


def patch_makefile(tree):
    path = tree / 'makedefs/MakeInc.kernel'
    text = path.read_text()
    if MAKE_MARKER in text:
        print(f'apply-bootstrap-link-skip: {path} already carries the change')
        return 0
    if MAKE_OLD not in text:
        print(f'apply-bootstrap-link-skip: expected do_build_all anchor missing from {path}. '
              f'UniXNU changed that rule; re-read this script before trusting the build.',
              file=sys.stderr)
        raise SystemExit(1)
    path.write_text(text.replace(MAKE_OLD, MAKE_NEW, 1))
    print(f'apply-bootstrap-link-skip: patched {path}')
    return 1


def patch_build_script(tree):
    path = tree / 'scripts/build-xnu-4k-baseline.sh'
    if not path.is_file():
        print(f'apply-bootstrap-link-skip: no {path}', file=sys.stderr)
        raise SystemExit(1)
    text = path.read_text()
    if SCRIPT_MARKER not in text:
        if SCRIPT_OLD not in text:
            print(f'apply-bootstrap-link-skip: the LD_KERNEL_ARCHIVES block is not in {path} as '
                  f'expected. UniXNU changed how it links the archives; re-read this script before '
                  f'trusting the build.', file=sys.stderr)
            raise SystemExit(1)
        text = text.replace(SCRIPT_OLD, SCRIPT_NEW, 1)
        if BOOTSTRAP_ASSIGNMENT not in text:
            print(f'apply-bootstrap-link-skip: no {BOOTSTRAP_ASSIGNMENT!r} in {path}; the '
                  f'conditional would never be true.', file=sys.stderr)
            raise SystemExit(1)
    if BUILD_MARKER not in text:
        if BUILD_OLD not in text:
            print(f'apply-bootstrap-link-skip: no {BUILD_OLD!r} in {path}; cannot hook the stub '
                  f'archive build.', file=sys.stderr)
            raise SystemExit(1)
        text = text.replace(BUILD_OLD, BUILD_NEW, 1)
    if HOOK_MARKER not in text:
        if CLONE_BLOCK not in text:
            print(f'apply-bootstrap-link-skip: no clone block {CLONE_BLOCK!r} in {path}; cannot '
                  f'hook it.', file=sys.stderr)
            raise SystemExit(1)
        text = text.replace(CLONE_BLOCK, HOOK_NEW, 1)
    if path.read_text() == text:
        print(f'apply-bootstrap-link-skip: {path} already carries the change')
        return 0
    path.write_text(text)
    print(f'apply-bootstrap-link-skip: patched {path}')
    return 1


def build_stubs(uni):
    """Copy package/BootstrapLinkStubs.c and its builder into the tree the script will link from.

    The device repository is not where the build script looks: it runs
    `python3 scripts/build-bootstrap-link-stubs.py` from the assembled tree, so the builder has to be
    in {tree}/scripts/ and the source in {tree}/package/. package/ is a symlink to the device
    repository, so the .c is already reachable; scripts/ is a copy, so the builder has to be placed.
    """
    here = Path(__file__).resolve().parent
    source = here / 'build-bootstrap-link-stubs.py'
    if not source.is_file():
        print(f'apply-bootstrap-link-skip: {source} is missing; the bootstrapped tree needs it '
              f'before its first make.', file=sys.stderr)
        raise SystemExit(1)
    placed = 0
    for tree in (uni, *(path.parent.parent for path in
                        sorted((uni / 'out').glob('**/tree/scripts/build-xnu-4k-baseline.sh')))):
        scripts = tree / 'scripts'
        if not scripts.is_dir():
            continue
        target = scripts / 'build-bootstrap-link-stubs.py'
        if target.is_file() and target.read_bytes() == source.read_bytes():
            continue
        target.write_bytes(source.read_bytes())
        print(f'apply-bootstrap-link-skip: placed {target}')
        placed += 1
    return placed


def main(argv):
    root = Path(argv[1]) if len(argv) > 1 else Path('.')

    # The build script is at the UniXNU root and always exists; the XNU tree may not yet.
    uni = root.resolve()
    if not (uni / 'scripts/build-xnu-4k-baseline.sh').is_file():
        candidate = uni / 'UniXNU'
        if (candidate / 'scripts/build-xnu-4k-baseline.sh').is_file():
            uni = candidate
        else:
            print(f'apply-bootstrap-link-skip: no scripts/build-xnu-4k-baseline.sh under '
                  f'{root.resolve()}; is this the UniXNU tree?', file=sys.stderr)
            return 2
    # The checkout and every assembled tree. tree.assemble() *copies* scripts/ into
    # out/<device>/<os>/<device>/tree/scripts/ (unixnu/tree.py, _copy_scripts), and that copy is the
    # one `unixnu build kernel` executes - so it is patched too. Both are always visited: running
    # with a path that happens to hold a scripts/ directory does not mean it holds every tree.
    tree_roots = [uni, *(path.parent.parent for path in
                         sorted((uni / 'out').glob('**/tree/scripts/build-xnu-4k-baseline.sh')))]

    changed = 0
    for tree in dict.fromkeys(tree_roots):
        changed += patch_build_script(tree)

    stubs = build_stubs(tree_roots[0])

    trees = [tree for tree in map(find_xnu_tree, tree_roots) if tree]
    if not trees:
        # Expected on a cold checkout: the clone does not exist yet, and the build script calls this
        # script again right after making it.
        print('apply-bootstrap-link-skip: XNU tree not created yet; the build script will call '
              'this script again once it is (see the hook above the .cache/xnu-work clone)')
    else:
        for tree in dict.fromkeys(trees):
            changed += patch_makefile(tree)

    if not changed and not stubs:
        print('apply-bootstrap-link-skip: nothing to do')
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
