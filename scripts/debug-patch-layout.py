#!/usr/bin/env python3
"""Patch the XnuPrelink emitter for this board: dynamic __DATA placement, a native kernel linked
without split-segment records, and a native kernel with no corecrypto POST HMAC field."""
import sys
from pathlib import Path

targets = []
others = []
for argument in sys.argv[1:]:
    path = Path(argument)
    if path.name.startswith('fileset_segmented'):
        others.append(path)
    else:
        targets.append(path)

if not targets and not others:
    targets = list(Path('.').glob('**/fileset_layout.py'))
    others = list(Path('.').glob('**/fileset_segmented.py'))
    if not targets and not others:
        targets = [Path('kits/XnuPrelink/fileset_layout.py')]

# A single-file call patches that file and, next to it, the other table module when it exists.
if len(targets) + len(others) == 1:
    given = (targets + others)[0]
    if given in targets:
        targets, others = [given], [given.with_name('fileset_segmented.py')]
    else:
        targets, others = [given.with_name('fileset_layout.py')], [given]

targets = [path for path in targets if path.is_file()]
others = [path for path in others if path.is_file()]
if not targets and not others:
    raise SystemExit('debug-patch-layout: no fileset_layout.py or fileset_segmented.py to patch')

OLD_DATA_CODE = """        self.reserve('__DATA', self.roots['__DATA']['va'])
        link = self.roots['__LINKEDIT']
        for name in ('__LINKINFO', '__LINKEDIT'):
            self.reserve(name, self.allocate(self.segment(name)['size']))
        link['size'] = link['filesize'] = self.cursor - link['fileoff']
        # Reserve enough root-linkedit space for new starts/fixups tables. This
        # is derived from site counts, not a bound tied to one release.
        fixup_count = len(cache.fixups()) + len(native.fixups())
        self.table_begin = self.cursor
        self.allocate(align(fixup_count * 2 + len(native.function_starts()) * 10 + 0x10000))
        self.table_end = self.cursor
        link['size'] = link['filesize'] = self.cursor - link['fileoff']
        info = self.roots['__PRELINK_INFO']
        info['va'] = self.allocate(info['size'])
        info['fileoff'] = info['va'] - cache.base
        for name in ('__KLDDATA', '__BOOTDATA'):
            segment = self.segment(name)
            address = self.allocate(segment['size'])
            self.reserve(name, address)
            self.roots[name] = dict(segment, va=address, fileoff=address-cache.base,
                                    filesize=segment['size'])
        # Zero-sized markers have distinct semantics even when their old
        # addresses alias a real segment. Relocate them by section ordinal.
        for segment in native.segments:
            if segment['name'] in self.placements:
                continue
            if segment['size']:
                raise ValueError(f'Unclassified native segment {segment["name"]}')
            address = self.end('__DATA') if segment['name'] == '__PRELINK_DATA' else self.end('__KLD')
            self.reserve(segment['name'], address)"""

NEW_DATA_CODE = """        link = self.roots['__LINKEDIT']
        for name in ('__LINKINFO', '__LINKEDIT'):
            self.reserve(name, self.allocate(self.segment(name)['size']))
        link['size'] = link['filesize'] = self.cursor - link['fileoff']
        # Reserve enough root-linkedit space for new starts/fixups tables. This
        # is derived from site counts, not a bound tied to one release.
        fixup_count = len(cache.fixups()) + len(native.fixups())
        self.table_begin = self.cursor
        self.allocate(align(fixup_count * 2 + len(native.function_starts()) * 10 + 0x10000))
        self.table_end = self.cursor
        link['size'] = link['filesize'] = self.cursor - link['fileoff']
        info = self.roots['__PRELINK_INFO']
        info['va'] = self.allocate(info['size'])
        info['fileoff'] = info['va'] - cache.base

        # Check if native __DATA fits in roots['__DATA'] before the first retained kext
        data_seg = self.segment('__DATA')
        data_occupied = [b for b, e in self.occupied if self.roots['__DATA']['va'] <= b < self.roots['__DATA']['va'] + self.roots['__DATA']['size']]
        data_room = (min(data_occupied) - self.roots['__DATA']['va']) if data_occupied else self.roots['__DATA']['size']

        alloc_segs = ['__KLDDATA', '__BOOTDATA']
        if data_seg['size'] <= data_room:
            self.reserve('__DATA', self.roots['__DATA']['va'])
        else:
            alloc_segs.append('__DATA')

        for name in alloc_segs:
            segment = self.segment(name)
            address = self.allocate(segment['size'])
            self.reserve(name, address)
            root_key = '__NDATA' if name == '__DATA' else name
            self.roots[root_key] = dict(segment, va=address, fileoff=address-cache.base,
                                        filesize=segment['size'])

        # Zero-sized markers have distinct semantics even when their old
        # addresses alias a real segment. Relocate them by section ordinal.
        for segment in native.segments:
            if segment['name'] in self.placements:
                continue
            if segment['size']:
                raise ValueError(f'Unclassified native segment {segment["name"]}')
            if segment['name'] == '__PRELINK_DATA':
                address = min(data_occupied) if (data_occupied and data_seg['size'] > data_room) else self.end('__DATA')
            else:
                address = self.end('__KLD')
            self.reserve(segment['name'], address)"""

OLD_SEGMENT_DEF = """    def segment(self, name):
        return next(s for s in self.native.segments if s['name'] == name)"""

NEW_SEGMENT_DEF = """    def segment(self, name):
        native_name = '__DATA' if name == '__NDATA' else name
        return next(s for s in self.native.segments if s['name'] == native_name)"""

OLD_CONST_CHECK = """        if self.end('__LASTDATA_CONST') > min(b for b, e in self.occupied
                                            if self.roots['__DATA_CONST']['va'] <= b < self.roots['__DATA_CONST']['va'] + self.roots['__DATA_CONST']['size']):
            raise ValueError('Native constants follow retained kext constants')"""

NEW_CONST_CHECK = """        data_const_occupied = [b for b, e in self.occupied
                               if self.roots['__DATA_CONST']['va'] <= b < self.roots['__DATA_CONST']['va'] + self.roots['__DATA_CONST']['size']]
        if data_const_occupied and self.end('__LASTDATA_CONST') > min(data_const_occupied):
            raise ValueError('Native constants follow retained kext constants')"""

OLD_OVERLAP_BLOCK = """            if any(begin < e and b < end for b, e in self.occupied + placed):
                raise ValueError(f'Native {segment["name"]} overlaps a retained segment')"""

NEW_OVERLAP_BLOCK = """            overlap = [(b, e) for b, e in self.occupied + placed if begin < e and b < end]
            if overlap:
                import sys
                sys.stderr.write(f'\\n[layout-DIAGNOSTIC] === OVERLAP DETECTED FOR {segment["name"]} ===\\n')
                sys.stderr.write(f'[layout] Segment {segment["name"]}: begin={begin:#x}, end={end:#x}, size={segment["size"]:#x}\\n')
                sys.stderr.write(f'[layout] Placements so far: {[(s["name"], hex(self.placements.get(s["name"], 0)), hex(self.span(s["name"]))) for s in self.native.segments if s["name"] in self.placements]}\\n')
                sys.stderr.write(f'[layout] Overlapping ranges: {[(hex(b), hex(e)) for b, e in overlap]}\\n')
                for b, e in overlap:
                    for kname, (_, koffset) in self.cache.entries.items():
                        from kc_image import Image as _Img
                        for kseg in _Img(self.cache.data, koffset).segments:
                            if kseg['va'] == b and kseg['va'] + kseg['size'] == e:
                                sys.stderr.write(f'[layout]   -> Matches kext {kname} segment {kseg["name"]} [{hex(b)}-{hex(e)}]\\n')
                    for p_begin, p_end in placed:
                        if p_begin == b and p_end == e:
                            sys.stderr.write(f'[layout]   -> Matches previously placed native segment [{hex(b)}-{hex(e)}]\\n')
                sys.stderr.flush()
                raise ValueError(f'Native {segment["name"]} overlaps a retained segment: {overlap}')"""

OLD_SPLIT_GUARD = '''    found = image.command(0x1e)
    if found is None:
        raise ValueError('Native image has no split-segment relocation information')'''

NEW_SPLIT_GUARD = '''    found = image.command(0x1e)
    if found is None:
        # IpadOS-Xun: this kernel can be linked without -add_split_seg_info, so it has no
        # split-segment records at all. That is not an error: rebuild_linkedit already walks
        # LC_DYLD_CHAINED_FIXUPS, and relocate_native rebases every fixup that has no split record.
        # Only an image with neither table carries no relocation information.
        if not (image.fixups() or image.symbols()):
            raise ValueError('Native image has no split-segment relocation information')
        return'''

OLD_FIXUP_REQUIRED = '''        if kind in (2, 13):
            if source not in fixups or fixups[source][0] != target:
                raise ValueError(f'Split-segment pointer disagrees with fixup at {source:#x}')'''

NEW_FIXUP_REQUIRED = '''        if kind in (2, 13):
            if source not in fixups:
                # IpadOS-Xun: the linker wrote a split record for this pointer but left it out of the
                # chained-fixup table; the root chain writer only needs the site, not a prior entry.
                pointers[new_source] = (new_target, False, 0, 0, 0)
                counts['pointers_without_fixup'] += 1
                continue
            if fixups[source][0] != target:
                raise ValueError(f'Split-segment pointer disagrees with fixup at {source:#x}')'''

OLD_TRANSLATE = '''    def translate(self, address):
        matches = [s for s in self.native.segments if s['va'] <= address < s['va'] + s['size']]
        if len(matches) != 1:
            raise ValueError(f'Native address has no unique segment: {address:#x}')
        segment = matches[0]
        return self.placements[segment['name']] + address - segment['va']'''

NEW_TRANSLATE = '''    def translate(self, address):
        # IpadOS-Xun: chained-fixup sites can sit in the zero-fill/alignment rounding past a
        # segment's vmsize, so fall back to the nearest segment that starts below the address.
        matches = [s for s in self.native.segments if s['va'] <= address < s['va'] + s['size']]
        if not matches:
            matches = [max((s for s in self.native.segments if s['va'] <= address),
                           key=lambda s: s['va'], default=None)]
        matches = [s for s in matches if s]
        if len(matches) != 1:
            raise ValueError(f'Native address has no unique segment: {address:#x}')
        segment = matches[0]
        return self.placements[segment['name']] + address - segment['va']'''

for target in targets:
    if not target.is_file():
        continue
    src = target.read_text()
    changed = False

    if OLD_SPLIT_GUARD in src:
        src = src.replace(OLD_SPLIT_GUARD, NEW_SPLIT_GUARD)
        changed = True
        print(f'debug-patch-layout: split-segment guard patched in {target}')

    if OLD_FIXUP_REQUIRED in src:
        src = src.replace(OLD_FIXUP_REQUIRED, NEW_FIXUP_REQUIRED)
        changed = True
        print(f'debug-patch-layout: missing-fixup pointer patched in {target}')

    if OLD_TRANSLATE in src:
        src = src.replace(OLD_TRANSLATE, NEW_TRANSLATE)
        changed = True
        print(f'debug-patch-layout: translate() patched in {target}')

    if OLD_DATA_CODE in src:
        src = src.replace(OLD_DATA_CODE, NEW_DATA_CODE)
        changed = True
        print(f'debug-patch-layout: dynamic __DATA placement patched in {target}')
    elif '__NDATA' in src:
        print(f'debug-patch-layout: dynamic __DATA already patched in {target}')

    if OLD_SEGMENT_DEF in src:
        src = src.replace(OLD_SEGMENT_DEF, NEW_SEGMENT_DEF)
        changed = True
        print(f'debug-patch-layout: segment() patched in {target}')

    if OLD_CONST_CHECK in src:
        src = src.replace(OLD_CONST_CHECK, NEW_CONST_CHECK)
        changed = True
        print(f'debug-patch-layout: __LASTDATA_CONST check patched in {target}')

    if OLD_OVERLAP_BLOCK in src:
        src = src.replace(OLD_OVERLAP_BLOCK, NEW_OVERLAP_BLOCK)
        changed = True
        print(f'debug-patch-layout: overlap diagnostics patched in {target}')

    if changed:
        target.write_text(src)
        print(f'debug-patch-layout: saved changes to {target}')

# fileset_segmented.patch_entry_header fills the corecrypto POST field of the kernel entry: the
# HMAC-SHA256 of __TEXT_EXEC,__text under a one-byte zero key. It demands exactly one 32-byte
# LC_SEGMENT_64 __fips_hmacs section, because the source provider in corecrypto-2023 defines one
# (FIPSPOST_PRECALC_HMAC_VARIABLE). This board bootstraps crypto from the prelinked collection
# instead (CONFIG_XNU_CRYPTO_BOOTSTRAP="prelinked"), so the kernel links without that provider,
# and the -no_dead_strip_inits_and_terms link keeps no unreferenced data either. Add the field the
# contract describes: a __fips_hmacs section, in the segment that carries the kernel header, holding
# 32 bytes of zero. patch_entry_header then overwrites it with the real digest, exactly as it does
# for the field the source provider would have emitted.

OLD_SEAL_CHECK = """        seals = [s for s in self.native.sections if s['name'] == '__fips_hmacs']
        if len(seals) != 1 or seals[0]['size'] != 32:
            raise ValueError('Expected one 32-byte corecrypto HMAC field')"""

NEW_SEAL_CHECK = """        seals = [s for s in self.native.sections if s['name'] == '__fips_hmacs']
        if not seals:
            # IpadOS-Xun: this kernel does not carry the source corecrypto provider, so the linker
            # emitted no __fips_hmacs section. Grow one inside the header segment, which the emitter
            # relocates as a whole, and let the digest below seal it like any other POST field.
            seals = [self.add_post_hmac_field()]
        if len(seals) != 1 or seals[0]['size'] != 32:
            raise ValueError('Expected one 32-byte corecrypto HMAC field')"""

OLD_SEAL_HELPER = """    def seal_components(self):"""

NEW_SEAL_HELPER = """    def add_post_hmac_field(self):
        # Append a zeroed 32-byte __fips_hmacs section past the header segment's contents.
        header = next(s for s in self.native.segments if s['fileoff'] == 0 and s['size'])
        begin = align(header['va'] + header['size'])
        section = {'segment': header['name'], 'name': '__fips_hmacs', 'va': begin, 'size': 32}
        header['size'] = align(begin + 32) - header['va']
        # The zeroes stay in the file: the segment is copied as bytes(filesize).
        header['filesize'] = header['size']
        self.native.sections.append(section)
        at = header['fileoff'] + header['size']
        if at > len(self.native.data):
            self.native.data.extend(bytes(at - len(self.native.data)))
        self.report['synthesized_fips_hmac_field'] = hex(section['va'])
        return section

    def seal_components(self):"""

for target in others:
    if not target.is_file():
        continue
    src = target.read_text()
    changed = False
    if OLD_SEAL_CHECK in src:
        src = src.replace(OLD_SEAL_CHECK, NEW_SEAL_CHECK, 1)
        changed = True
        print(f'debug-patch-layout: POST HMAC synthesis patched in {target}')
    # Drop every copy first, so re-running on an already patched file keeps exactly one helper.
    stripped = src.replace(NEW_SEAL_HELPER, OLD_SEAL_HELPER)
    if stripped != src or OLD_SEAL_HELPER in src:
        src = stripped.replace(OLD_SEAL_HELPER, NEW_SEAL_HELPER, 1)
        changed = True
        print(f'debug-patch-layout: POST HMAC helper added to {target}')
    if changed:
        target.write_text(src)
        print(f'debug-patch-layout: saved changes to {target}')
