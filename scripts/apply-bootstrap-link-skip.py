#!/usr/bin/env python3
"""Stop the XNU bootstrap pass at object compilation instead of at the link.

Why this exists
---------------
`unixnu build kernel` runs a bootstrap pass first (`XNU_BOOTSTRAP=1`) and deliberately tolerates
its failure, because that pass only has to leave compile records (`*.o.json`, `*.cpo.json`) and the
Kernel.framework headers behind. It raises only if `startup.o.json` or `kern/clock.h` is missing.

That assumption holds for a bare XNU. It does not hold for this board:

    scripts/build-xnu-4k-baseline.sh
    if [ "${XNU_SOURCE_CORECRYPTO14:-0}" = 1 ] && [ "$BOOTSTRAP" = 0 ]; then
        ...every KERNEL_EXTRA_ARCHIVES entry...

The kernel built here turns on CONFIG_XNU_SOURCE_CORECRYPTO14, XNU_NATIVE_RAM_BLOCK and
XNU_SHENG_PMGR, and those make the kernel *require* archives (corecrypto, RamBlock, PMGR) that are
only linked when BOOTSTRAP=0. So the bootstrap link cannot succeed by construction, and it dies
earlier than the design assumes - before iokit/Kernel/IOPlatformExpert.cpp has been compiled.

Without IOPlatformExpert.cpo.json, scripts/build-xun-source-storage.py stops with "Missing ...cpo.json"
and the real pass then fails at the link. One cause, and the symptoms never point at the bootstrap
pass.

What this changes
-----------------
Two edits, both inside the XNU source tree:

1. `makedefs/MakeInc.kernel` - at component level the target that compiles every object and writes
   the file list is `do_all`:

       iokit/conf/Makefile.template
       $(COMPONENT).filelist: $(OBJS)
       do_all: $(COMPONENT).filelist
       do_build_all:: do_all

   and `MakeInc.kernel` adds a second prerequisite to `do_build_all` that is the actual link. With
   BOOTSTRAP=1 that prerequisite is dropped, so the pass compiles everything and links nothing.
   Every .o.json and .cpo.json lands; the link - which could not have worked - is skipped rather
   than failed.

2. `scripts/build-xnu-4k-baseline.sh` - the condition has to be visible to make. The driver exports
   XNU_BOOTSTRAP, the script copies it into BOOTSTRAP with `BOOTSTRAP=${XNU_BOOTSTRAP:-0}` and does
   not export it, and its make command line does not pass it either, so without this edit the new
   conditional would never be true. The patch adds `BOOTSTRAP="$BOOTSTRAP"` to the make command
   line, the same way the script already hands over LD_KERNEL_ARCHIVES.

Where the tree is, and why this runs itself twice
--------------------------------------------------
There is no XNU source at the UniXNU root: the drivers build against a checkout at
`{tree}/.cache/xnu-work`, which `unixnu/patches.py` clones inside `unixnu build kernel` - after every
CI step that could patch it has already run. So on a cold checkout the tree does not exist when this
script is called, and nothing would patch `makedefs/MakeInc.kernel`.

The fix is in the same edit: `scripts/build-xnu-4k-baseline.sh` is patched to call this script again,
immediately *after* its `.cache/xnu-work` clone. That placement matters - a hook placed before the
clone always found no tree and reported "XNU tree not created yet", which is what CI showed while
the bootstrap pass kept linking. The build script then reaches the clone, finds the tree, and this
script runs again from inside it and patches the makefile. Every step is idempotent.

There is a second copy of that script, and it is the one that runs. `tree.assemble()`
(`unixnu/tree.py`, `_copy_scripts`) copies `{unixnu}/scripts/` into
`out/<device>/<os>/<device>/tree/scripts/`, and `unixnu build kernel` executes
`{tree}/scripts/build-xnu-4k-baseline.sh` - not the checkout at the root. Patching only the root copy
edited a file nobody ran, so the hook never even existed in the executed script. This script now
patches every `out/**/tree/scripts/build-xnu-4k-baseline.sh` it can find as well, which is why CI
runs `unixnu tree` before calling it: that assembles the copies so they can be patched. A later
`tree.assemble()` re-copies only files whose content differs, and the root copy is patched too, so
the two stay identical.

Applied to the UniXNU checkout at build time, not carried here, because UniXNU is checked out fresh
by CI and a file in this repository would not reach it.

When this can go away
---------------------
When the framework makes `build_all` independent of `do_build_kernel` under XNU_BOOTSTRAP, or when
the archive blocks stop depending on BOOTSTRAP. Until then this is a patch on someone else's tree,
and it says so.
"""
from pathlib import Path
import sys

MAKE_MARKER = '# --- IpadOS-Xun: keep the bootstrap pass off the link ---'

# BOOTSTRAP, not XNU_BOOTSTRAP: see the note above about how the script passes it on. filter()
# treats an unset or empty value as a normal build, so only a literal 1 skips the link.
MAKE_OLD = """do_build_all:: do_build_kernel

.PHONY: do_build_kernel
"""

MAKE_NEW = """# --- IpadOS-Xun: keep the bootstrap pass off the link ---
# Under BOOTSTRAP=1 the pass only has to produce compile records and file lists, and its link cannot
# succeed: KERNEL_EXTRA_ARCHIVES is gated on BOOTSTRAP=0 while this board's defconfig makes the
# corecrypto/RamBlock/PMGR archives mandatory. Dropping the prerequisite compiles every object
# (including the .cpo.json the archive builders read) and skips the link instead of failing it.
ifneq ($(filter 1,$(BOOTSTRAP)),)
do_build_all:: do_build_kernel_skipped
.PHONY: do_build_kernel_skipped
do_build_kernel_skipped:
\t@echo "kernel: bootstrap pass - objects compiled, link skipped (archives are not linked here)"
else
do_build_all:: do_build_kernel
endif

.PHONY: do_build_kernel
"""

SCRIPT_MARKER = '# --- IpadOS-Xun: hand BOOTSTRAP to make ---'
SCRIPT_OLD = '  CFLAGS_EXTRA="$EXTRA_CFLAGS" "${EXTRA_MAKE_ARGS[@]}"'
SCRIPT_NEW = '  CFLAGS_EXTRA="$EXTRA_CFLAGS" "${EXTRA_MAKE_ARGS[@]}" BOOTSTRAP="$BOOTSTRAP"'
# export, not a bare assignment, and this is the part that made the first three attempts fail.
# The top-level make runs `build: build_all_bootstrap`, and makedefs/MakeInc.top expands that into
# one sub-make per build configuration, invoked from TOP_LEVEL_EACH_BUILD_CONFIG_BOOTSTRAP_template
# with an explicit list of variables - CURRENT_KERNEL_CONFIG, OBJROOT, TARGET and friends - that
# does not include BOOTSTRAP, and without -e. A `BOOTSTRAP=1` on the command line therefore reaches
# the top-level make and stops there; makedefs/MakeInc.kernel, which is read by the sub-make in the
# objdir, always saw it unset and kept the do_build_kernel prerequisite. Only an exported variable
# survives into that sub-make.
BOOTSTRAP_ASSIGNMENT = 'BOOTSTRAP=${XNU_BOOTSTRAP:-0}'
BOOTSTRAP_EXPORTED = 'export BOOTSTRAP'

# The clone of .cache/xnu-work: once it exists, makedefs/MakeInc.kernel can be patched. `unixnu
# build kernel` runs `unixnu/patches.py` first and that has already cloned the tree by the time this
# script starts, so the clone block below usually does nothing; it is kept because the script also
# runs standalone. Line 34 is the same in this script and in patches.py.
# The clone block ends with `fi` on its own line, and the hook has to sit *after* it: the clone is
# what creates .cache/xnu-work, so a hook placed before it always reports "XNU tree not created yet".
CLONE_BLOCK = 'if [ ! -d .cache/xnu-work/.git ]; then\n  git clone --shared refer/xnu .cache/xnu-work\nfi\n'
HOOK_MARKER = '# --- IpadOS-Xun: patch the XNU tree now that it exists ---'
HOOK_NEW = (
    CLONE_BLOCK +
    HOOK_MARKER + '\n'
    '# Patches makedefs/MakeInc.kernel so the bootstrap pass compiles every object and skips the link\n'
    '# it cannot make, and hands BOOTSTRAP to make. Idempotent; a no-op once both edits are in place.\n'
    '# The echo is not decoration: this runs inside `unixnu build kernel`, whose stdout goes to a log\n'
    '# file that is only tailed on failure, so otherwise there is no way to tell a skipped hook from\n'
    '# one that ran. stderr because the driver keeps the build log to itself and only replays the\n'
    '# last thirty lines of a failed sub-build on stderr; anything on stdout is lost when the hook\n'
    '# sits at the top of a log that goes on to print hundreds of symbols.\n'
    '# The script runs under set -u and BOOTSTRAP is assigned further down, so both names here\n'
    '# take a default rather than an expansion.\n'
    'echo "build-xnu-4k-baseline: hook ran; XNU_BOOTSTRAP=${XNU_BOOTSTRAP:-unset} '
    'IPADOS_XUN_BOOTSTRAP_FIX=${IPADOS_XUN_BOOTSTRAP_FIX:-unset}" >&2\n'
    'if [ -n "${IPADOS_XUN_BOOTSTRAP_FIX:-}" ]; then\n'
    '  python3 "$IPADOS_XUN_BOOTSTRAP_FIX" "$ROOT" || exit 1\n'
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
    # out/xun/tree and out/feeds/xnu-* are the other places a prepared tree can sit, depending on
    # which stage last touched it.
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
    if SCRIPT_MARKER in text:
        print(f'apply-bootstrap-link-skip: {path} already carries the change')
        return 0
    if SCRIPT_OLD not in text:
        print(f'apply-bootstrap-link-skip: expected make invocation missing from {path}. UniXNU '
              f'changed how it calls make; re-read this script before trusting the build.',
              file=sys.stderr)
        raise SystemExit(1)
    if BOOTSTRAP_ASSIGNMENT not in text:
        print(f'apply-bootstrap-link-skip: no {BOOTSTRAP_ASSIGNMENT!r} in {path}; the conditional '
              f'would never be true.', file=sys.stderr)
        raise SystemExit(1)
    text = text.replace(SCRIPT_OLD, SCRIPT_NEW, 1)
    if BOOTSTRAP_EXPORTED not in text:
        text = text.replace(BOOTSTRAP_ASSIGNMENT,
                            f'{BOOTSTRAP_ASSIGNMENT}\n# Needed by the per-configuration sub-make that reads makedefs/MakeInc.kernel.\n'
                            f'{BOOTSTRAP_EXPORTED}', 1)
    # The note goes above the assignment, not above the make line: that line runs across several
    # backslash continuations, so a "#" after its arguments would comment out the rest of it, and
    # nothing may be prepended to the file because line 1 is the shebang.
    text = text.replace(BOOTSTRAP_ASSIGNMENT,
                        f'{SCRIPT_MARKER}\n{BOOTSTRAP_ASSIGNMENT}', 1)
    if HOOK_MARKER not in text:
        if CLONE_BLOCK not in text:
            print(f'apply-bootstrap-link-skip: no clone block {CLONE_BLOCK!r} in {path}; cannot hook '
                  f'it.', file=sys.stderr)
            raise SystemExit(1)
        text = text.replace(CLONE_BLOCK, HOOK_NEW, 1)
    path.write_text(text)
    print(f'apply-bootstrap-link-skip: patched {path}')
    return 1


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

    changed = patch_build_script(uni)

    # tree.assemble() *copies* scripts/ into the assembled tree (unixnu/tree.py, _copy_scripts), and
    # that copy is what `unixnu build kernel` actually runs. Patching only the checkout at
    # {unixnu}/scripts/build-xnu-4k-baseline.sh therefore edits a file nobody executes whenever the
    # tree has already been assembled - the hook then never fires and the bootstrap pass still links.
    # Both copies are patched here; the tree one only when it exists.
    # {unixnu}/out/<device>/<os>/<device>/tree, so the copies are two to four levels down.
    tree_roots = [uni]
    for script in sorted((uni / 'out').glob('**/tree/scripts/build-xnu-4k-baseline.sh')):
        changed += patch_build_script(script.parent.parent)
        tree_roots.append(script.parent.parent)

    trees = [tree for tree in map(find_xnu_tree, tree_roots) if tree]
    if not trees:
        # Expected on a cold checkout: the clone does not exist yet, and the build script now calls
        # this script again right after making it.
        print('apply-bootstrap-link-skip: XNU tree not created yet; the build script will call '
              'this script again once it is (see the hook above the .cache/xnu-work clone)')
    else:
        for tree in dict.fromkeys(trees):
            changed += patch_makefile(tree)

    if not changed:
        print('apply-bootstrap-link-skip: nothing to do')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
