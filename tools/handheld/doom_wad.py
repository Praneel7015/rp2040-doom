#!/usr/bin/env python3
"""Prepare a Doom WAD, or an IWAD plus mods (PWADs), for the Pico handheld.

    doom_wad.py check  IWAD [PWAD...]
    doom_wad.py build  IWAD [PWAD...] -o Game.uf2 [--flash-mb 2] [--doom PATH]

`check` says whether the WADs can work on RP2040 Doom and why not.
`build` merges the PWADs into the IWAD (like Chocolate Doom's -merge),
converts what can be converted (MIDI music to MUS, WAV sounds to Doom's
format), runs whd_gen, checks the result fits the flash with room for saved
games, and packs Doom and the WAD into one .uf2 for the SD boot loader.

RP2040 Doom is the original ("vanilla") Doom engine squeezed into a
microcontroller: Boom, MBF, ZDoom and GZDoom mods (and so e.g. myhouse.wad)
cannot run, and maps must stay within the original engine's limits.

Copyright (c) 2026 Praneel7015. MIT License. Written with the help of an AI
assistant (Anthropic's Claude).
"""
import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, '..', '..'))

# Doom builds for the boot loader and where they expect the WAD.
TARGETS = {
    'tiny': ('doom_tiny_st7735_loader', 0x10044000, 'whx'),       # 2 MB boards
    'nost': ('doom_tiny_nost_st7735_loader', 0x1004A000, 'whd'),  # bigger flash
}
SAVE_ROOM_MIN = 32 * 1024  # flash kept free after the WAD for saved games
SAVE_ROOM_GOOD = 64 * 1024

MAP_LUMPS = ['THINGS', 'LINEDEFS', 'SIDEDEFS', 'VERTEXES', 'SEGS', 'SSECTORS',
             'NODES', 'SECTORS', 'REJECT', 'BLOCKMAP']

# Map lumps of other engines' map formats: the map can't load at all.
MAP_FOREIGN = {
    'TEXTMAP': 'UDMF map format (ZDoom/Eternity)',
    'BEHAVIOR': 'Hexen-format map (ZDoom)',
    'ZNODES': 'ZDoom node format',
}
# Code the mod needs another engine to run: hard errors.
CODE_FOREIGN = {
    'DECORATE': 'DECORATE actors (ZDoom/GZDoom)',
    'ZSCRIPT': 'ZScript (GZDoom)',
}
FOREIGN_LUMPS = dict(MAP_FOREIGN, **CODE_FOREIGN)
# Extras for other engines that vanilla ignores; many vanilla mods ship them.
IGNORED_LUMPS = {
    'MAPINFO': 'MAPINFO', 'ZMAPINFO': 'ZMAPINFO', 'GLDEFS': 'GLDEFS', 'SBARINFO': 'SBARINFO',
    'KEYCONF': 'KEYCONF', 'LOCKDEFS': 'LOCKDEFS', 'TEXTURES': 'TEXTURES', 'ANIMDEFS': 'ANIMDEFS',
    'SNDINFO': 'SNDINFO', 'MODELDEF': 'MODELDEF', 'DEHSUPP': 'DEHSUPP', 'LANGUAGE': 'LANGUAGE',
}
# Known IWADs: the device picks the game (Doom/Doom II/TNT/Plutonia/Freedoom)
# from the name whd_gen stores, so the merged WAD must keep the IWAD's name.
IWAD_NAMES = ('doom2.wad', 'plutonia.wad', 'tnt.wad', 'doom.wad', 'doom1.wad',
              'freedm.wad', 'freedoom2.wad', 'freedoom1.wad')
# Sector types vanilla handles (6 and 15 stop the game with an error when the
# player steps in, everything above 17 is Boom).
VANILLA_SECTOR_TYPES = set(range(18)) - {6, 15}
BOOM_LUMPS = {'ANIMATED': 'Boom animated textures', 'SWITCHES': 'Boom switches',
              'TRANTBL0': 'Boom translucency', 'OPTIONS': 'MBF21 options',
              'UMAPINFO': 'UMAPINFO (Boom-family map info)', 'DSDHACKED': 'DSDHacked'}


class Problem(Exception):
    pass


_THINGS = None


def thing_sprites():
    """{doomednum: sprite name} of every thing the engine knows, read from
    src/doom/info.c; None if the source isn't there."""
    global _THINGS
    if _THINGS is None:
        import re
        path = os.path.join(REPO, 'src', 'doom', 'info.c')
        try:
            src = open(path).read()
        except OSError:
            _THINGS = {}
            return None
        states = {}
        for m in re.finditer(r'STATE\(SPR_(\w+),[^\n]*//\s*(S_\w+)', src):
            states[m.group(2)] = m.group(1)
        _THINGS = {}
        for m in re.finditer(r'(-?\d+),\s*//\s*doomednum\s*\n\s*(S_\w+),\s*//\s*spawnstate', src):
            num = int(m.group(1))
            if num > 0:
                _THINGS[num] = states.get(m.group(2), '')
        for n in (1, 2, 3, 4, 11):   # player and deathmatch starts
            _THINGS[n] = ''
    return _THINGS or None


# ---------------------------------------------------------------- WAD I/O ----

class Wad:
    def __init__(self, kind, lumps):
        self.kind = kind          # 'IWAD' or 'PWAD'
        self.lumps = lumps        # list of [name, data]

    @staticmethod
    def read(path):
        with open(path, 'rb') as f:
            d = f.read()
        if d[:4] == b'PK\x03\x04':
            raise Problem(f'{path}: a PK3/ZIP file. That is a ZDoom/GZDoom format; '
                          'RP2040 Doom only takes classic .wad files.')
        if len(d) < 12 or d[:4] not in (b'IWAD', b'PWAD'):
            raise Problem(f'{path}: not a WAD file')
        kind, n, off = struct.unpack_from('<4sii', d)
        if n < 0 or off < 12 or off + 16 * n > len(d):
            raise Problem(f'{path}: damaged WAD directory')
        lumps = []
        for i in range(n):
            pos, size, name = struct.unpack_from('<ii8s', d, off + 16 * i)
            if pos < 0 or size < 0 or pos + size > len(d):
                raise Problem(f'{path}: lump {i} points outside the file')
            name = name.split(b'\0')[0].decode('latin-1').upper()
            lumps.append([name, d[pos:pos + size]])
        return Wad(kind.decode(), lumps)

    def write(self, path):
        body = bytearray()
        dirs = bytearray()
        for name, data in self.lumps:
            dirs += struct.pack('<ii8s', 12 + len(body), len(data), name.encode('latin-1')[:8])
            body += data
        with open(path, 'wb') as f:
            f.write(struct.pack('<4sii', self.kind.encode(), len(self.lumps), 12 + len(body)))
            f.write(body)
            f.write(dirs)

    def names(self):
        return [n for n, _ in self.lumps]

    def index(self, name, start=0, end=None):
        end = len(self.lumps) if end is None else end
        for i in range(start, end):
            if self.lumps[i][0] == name:
                return i
        return -1


def is_map_marker(name):
    return (len(name) == 4 and name[0] == 'E' and name[2] == 'M' and name[1].isdigit() and name[3].isdigit()) or \
           (len(name) == 5 and name.startswith('MAP') and name[3:].isdigit())


def namespace(wad, starts, ends):
    """(start, end) indices of the first marker pair found, or None."""
    for s in starts:
        i = wad.index(s)
        if i >= 0:
            for e in ends:
                j = wad.index(e, i + 1)
                if j >= 0:
                    return i, j
    return None


SPRITE_NS = (('S_START', 'SS_START'), ('S_END', 'SS_END'))
FLAT_NS = (('F_START', 'FF_START'), ('F_END', 'FF_END'))
PATCH_NS = (('P_START', 'PP_START'), ('P_END', 'PP_END'))


def split_pwad(wad):
    """A PWAD's lumps sorted into maps, sprites, flats, patches and others."""
    maps, sprites, flats, patches, other = [], [], [], [], []
    i = 0
    where = None
    L = wad.lumps
    while i < len(L):
        name, data = L[i]
        if name in ('S_START', 'SS_START'):
            where = sprites
        elif name in ('F_START', 'FF_START'):
            where = flats
        elif name in ('P_START', 'PP_START'):
            where = patches
        elif name in ('S_END', 'SS_END', 'F_END', 'FF_END', 'P_END', 'PP_END'):
            where = None
        elif name in ('F1_START', 'F1_END', 'F2_START', 'F2_END', 'F3_START', 'F3_END',
                      'P1_START', 'P1_END', 'P2_START', 'P2_END', 'P3_START', 'P3_END'):
            pass
        elif where is None and is_map_marker(name):
            block = [L[i]]
            j = i + 1
            while j < len(L) and L[j][0] in MAP_LUMPS + list(MAP_FOREIGN) + ['ENDMAP', 'SCRIPTS', 'LEAFS', 'LIGHTS', 'MACROS', 'GL_VERT', 'GL_SEGS', 'GL_SSECT', 'GL_NODES', 'GL_PVS']:
                block.append(L[j])
                j += 1
                if block[-1][0] == 'ENDMAP':
                    break
            maps.append(block)
            i = j
            continue
        elif where is not None:
            where.append(L[i])
        else:
            other.append(L[i])
        i += 1
    return maps, sprites, flats, patches, other


# ------------------------------------------------------------- checks ----

def map_problems(block):
    """(problems, problems_on_2MB, thing sprites used) of one map block."""
    name = block[0][0]
    lumps = {n: d for n, d in block[1:]}
    out, tiny = [], []
    sprites = set()
    for n in lumps:
        if n in MAP_FOREIGN:
            out.append(f'{name}: {MAP_FOREIGN[n]}')
    if out:
        return out, tiny, sprites
    for n in ('THINGS', 'LINEDEFS', 'SIDEDEFS', 'VERTEXES', 'SECTORS', 'REJECT'):
        if n not in lumps:
            out.append(f'{name}: no {n} lump')
    for n in ('SEGS', 'SSECTORS', 'NODES', 'BLOCKMAP'):
        if not lumps.get(n):
            out.append(f'{name}: no {n}; build the nodes first (e.g. with ZokumBSP or ZenNode)')
    if out:
        return out, tiny, sprites
    order = [n for n, _ in block[1:11]]
    if order != MAP_LUMPS:
        out.append(f'{name}: map lumps out of order ({" ".join(order)})')
    ld = lumps['LINEDEFS']
    if len(ld) % 14:
        out.append(f'{name}: LINEDEFS is not in Doom format')
        return out, tiny, sprites
    lines = [struct.unpack_from('<HHHHH', ld, k) for k in range(0, len(ld), 14)]
    boom = sorted({l[3] for l in lines if l[3] > 141})
    if boom:
        out.append(f'{name}: Boom/MBF line types (e.g. {boom[0]}): needs a Boom-compatible port')
    big = sorted({l[4] for l in lines if l[4] > 255})
    if big:
        tiny.append(f'{name}: line tag {big[0]} (the 2 MB format stores tags up to 255)')
    sec = lumps['SECTORS']
    if len(sec) % 26 == 0:
        secs = [struct.unpack_from('<HH', sec, k + 22) for k in range(0, len(sec), 26)]
        bad = sorted({sp for sp, _ in secs if sp not in VANILLA_SECTOR_TYPES})
        if bad:
            why = 'Boom sector types' if bad[-1] > 17 else 'sector type the original engine stops on'
            out.append(f'{name}: {why} (e.g. {bad[-1]})')
        btag = sorted({t for _, t in secs if t >= 254 and t not in (666, 667, 999)})
        if btag:
            tiny.append(f'{name}: sector tag {btag[0]} (the 2 MB format takes tags below 254)')
    else:
        out.append(f'{name}: SECTORS is not in Doom format')
    known = thing_sprites()
    th = lumps['THINGS']
    if known and len(th) % 10 == 0:
        unknown = set()
        for k in range(0, len(th), 10):
            typ, flags = struct.unpack_from('<HH', th, k + 6)
            if flags & 16:   # multiplayer only: not spawned in single player
                continue
            if typ not in known:
                unknown.add(typ)
            elif known[typ]:
                sprites.add(known[typ])
        if unknown:
            out.append(f'{name}: thing types the original engine doesn\'t know '
                       f'({", ".join(map(str, sorted(unknown)[:5]))}): the level would stop with an error')
    return out, tiny, sprites


# Doom on the RP2040 has about 56 KB for a level. id's shareware E1M1 (138
# things, 475 lines) fits; Freedoom's E1M1 (292 things, 1175 lines) runs out
# of memory while loading. In between is untested: warn, don't refuse.
MEM_OK_THINGS, MEM_OK_LINES = 150, 600
MEM_BAD_THINGS, MEM_BAD_LINES = 290, 1150


def map_memory_note(block):
    lumps = {n: d for n, d in block[1:]}
    things = len(lumps.get('THINGS', b'')) // 10
    lines = len(lumps.get('LINEDEFS', b'')) // 14
    if things >= MEM_BAD_THINGS or lines >= MEM_BAD_LINES:
        return 'too big', f'{block[0][0]} ({things} things, {lines} lines)'
    if things > MEM_OK_THINGS or lines > MEM_OK_LINES:
        return 'maybe', f'{block[0][0]} ({things} things, {lines} lines)'
    return None, None


def replaced_later(pwads, w, name):
    """Names of maps a later WAD in the list replaces (only the last counts)."""
    later = all(pw is not w for _, pw in pwads)   # the IWAD: every mod is later
    out = set()
    for _, pw in pwads:
        if later and pw.index(name) >= 0:
            out.add(name)
        if pw is w:
            later = True
    return out


def iwad_game(wad):
    names = set(wad.names())
    if 'MAP01' in names:
        return 'doom2'
    if 'E1M1' in names:
        return 'doom1-shareware' if 'E2M1' not in names else 'doom1'
    raise Problem('the IWAD has neither E1M1 nor MAP01')


def check(iwad_path, pwad_paths, notes):
    iwad = Wad.read(iwad_path)
    if iwad.kind != 'IWAD':
        raise Problem(f'{iwad_path}: is a PWAD (a mod). Give the game it needs first: '
                      'doom.wad, doom2.wad, freedoom1.wad or freedoom2.wad, then the mod.')
    game = iwad_game(iwad)
    pwads = [(p, Wad.read(p)) for p in pwad_paths]
    if pwads and game == 'doom1-shareware':
        raise Problem('the shareware DOOM1.WAD cannot be modified (id Software\'s '
                      'licence, and the engine refuses): use the full doom.wad or freedoom1.wad.')
    problems, tiny = [], []
    mem = {}
    have_sprites = set()
    used_sprites = {}
    for p, w in [(iwad_path, iwad)] + pwads:
        sp = namespace(w, *SPRITE_NS)
        if sp:
            have_sprites |= {n[:4] for n, _ in w.lumps[sp[0] + 1:sp[1]]}
        for name, data in w.lumps:
            if name in CODE_FOREIGN:
                problems.append(f'{os.path.basename(p)}: {CODE_FOREIGN[name]}')
            elif name in IGNORED_LUMPS:
                notes.append(f'{os.path.basename(p)}: {IGNORED_LUMPS[name]} is for other engines; ignored')
            if data[:4] == b'\x89PNG':
                problems.append(f'{os.path.basename(p)}: PNG graphics ({name}): ZDoom-family only')
        maps = split_pwad(w)[0]
        for block in maps:
            mname = block[0][0]
            if pwads and w is not iwad:
                if (game == 'doom2') != mname.startswith('MAP'):
                    problems.append(f'{os.path.basename(p)}: {mname} is for '
                                    f'{"Doom II" if mname.startswith("MAP") else "Doom 1"}, '
                                    f'but the IWAD is {"Doom II" if game == "doom2" else "Doom 1"}')
            mp, mt, ms = map_problems(block)
            if block[0][0] not in replaced_later(pwads, w, block[0][0]):
                kind, what = map_memory_note(block)
                if kind:
                    mem.setdefault(kind, []).append(f'{os.path.basename(p)}: {what}')
            problems += [f'{os.path.basename(p)}: {m}' for m in mp]
            tiny += [f'{os.path.basename(p)}: {m}' for m in mt]
            for spr in ms:
                used_sprites.setdefault(spr, f'{os.path.basename(p)}: {mname}')
        for name, _ in w.lumps:
            if name in BOOM_LUMPS:
                notes.append(f'{os.path.basename(p)}: {BOOM_LUMPS[name]} ({name}) is ignored; '
                             'the mod may expect a Boom-compatible port')
            if name == 'DEHACKED':
                notes.append(f'{os.path.basename(p)}: its DEHACKED changes (monsters, weapons, '
                             'text) are not applied: RP2040 Doom has no DeHackEd support')
    for spr, where in sorted(used_sprites.items()):
        if spr not in have_sprites:
            problems.append(f'{where}: uses things whose graphics ({spr}) neither the IWAD nor the mods '
                            'have (e.g. Doom II monsters on a Doom 1 IWAD)')
    if mem.get('too big'):
        notes.append('these levels are bigger than the RP2040 has memory for (about 56 KB a level; '
                     'Freedoom\'s E1M1 already runs out): Doom will stop when it loads them, '
                     'including in the title screen\'s demos: ' + ', '.join(mem['too big'][:8]) +
                     (' ...' if len(mem['too big']) > 8 else ''))
    if mem.get('maybe'):
        notes.append('these levels are bigger than id\'s first level and may not fit in memory '
                     '(untested): ' + ', '.join(mem['maybe'][:8]) + (' ...' if len(mem['maybe']) > 8 else ''))
    if thing_sprites() is None:
        notes.append('src/doom/info.c not found: thing types not checked')
    # dedupe, keep order
    seen = set()
    problems = [x for x in problems if not (x in seen or seen.add(x))]
    tiny = [x for x in tiny if not (x in seen or seen.add(x))]
    return iwad, game, pwads, problems, tiny


# -------------------------------------------------------------- merging ----

def valid_sprite_name(name):
    return len(name) >= 6 and name[5].isdigit() and int(name[5]) <= 8 and \
        (len(name) < 8 or (name[7].isdigit() and int(name[7]) <= 8))


def merge_sprites(iwad_sprites, pwad_sprites):
    """Chocolate Doom's -merge rule (w_merge.c: AddSpriteLump and
    SpriteLumpNeeded): fill each sprite frame's 8 rotations from the IWAD and
    then the PWAD; keep a lump only if some rotation still uses it."""
    frames = {}

    def slots(name, k):
        return frames.setdefault((name[:4], name[k]), [None] * 8)

    def add(i, name):
        if not valid_sprite_name(name):
            return
        for k in (4, 6):
            if k == 6 and len(name) < 8:
                break
            a = int(name[k + 1])
            sl = slots(name, k)
            if a == 0:
                sl[:] = [i] * 8
            else:
                sl[a - 1] = i

    def needed(i, name):
        if not valid_sprite_name(name):
            return True
        for k in (4, 6):
            if k == 6 and len(name) < 8:
                break
            a = int(name[k + 1])
            sl = slots(name, k)
            if (a == 0 and i in sl) or (a and sl[a - 1] == i):
                return True
        return False

    alll = list(iwad_sprites) + list(pwad_sprites)
    for i, (name, _) in enumerate(alll):
        add(i, name)
    return [list(l) for i, l in enumerate(alll) if needed(i, l[0])]


def merge(iwad, pwad):
    maps, sprites, flats, patches, other = split_pwad(pwad)
    L = iwad.lumps

    def ns_insert(ns, new, replace_fn):
        span = namespace(iwad, *ns)
        if span is None:
            raise Problem(f'the IWAD has no {ns[0][0]}/{ns[1][0]} section')
        s, e = span
        keep = [l for l in L[s + 1:e] if not replace_fn(l[0])]
        L[s + 1:e] = keep + [list(x) for x in new]

    if sprites:
        span = namespace(iwad, *SPRITE_NS)
        if span is None:
            raise Problem('the IWAD has no S_START/S_END section')
        s, e = span
        L[s + 1:e] = merge_sprites(L[s + 1:e], sprites)
    if flats:
        names = {n for n, _ in flats}
        ns_insert(FLAT_NS, flats, lambda n: n in names)
    if patches:
        names = {n for n, _ in patches}
        if namespace(iwad, *PATCH_NS):
            ns_insert(PATCH_NS, patches, lambda n: n in names)
        else:
            other = patches + other
    for block in maps:
        i = iwad.index(block[0][0])
        if i >= 0:
            j = i + 1
            while j < len(L) and L[j][0] in MAP_LUMPS:
                j += 1
            L[i:j] = [list(x) for x in block]
        else:
            L.extend(list(x) for x in block)
    for name, data in other:
        # replace the last lump of that name, or add it (as -merge does)
        i = len(L) - 1
        while i >= 0 and L[i][0] != name:
            i -= 1
        if i >= 0:
            L[i][1] = data
        else:
            L.append([name, data])


# --------------------------------------------------------- music / sound ----

def read_varlen(d, i):
    v = 0
    while True:
        b = d[i]
        i += 1
        v = (v << 7) | (b & 0x7f)
        if not b & 0x80:
            return v, i


def parse_midi(mid):
    """Standard MIDI file (format 0 or 1) -> (events, division): events are
    (tick, order, kind, channel, a, b); kind is 'tempo' or a MIDI status."""
    if mid[:4] != b'MThd':
        raise ValueError('not MIDI')
    hlen, fmt, ntracks, division = struct.unpack_from('>IHHH', mid, 4)
    if division & 0x8000:
        raise ValueError('SMPTE time division not supported')
    pos = 8 + hlen
    events = []
    order = 0
    for _ in range(ntracks):
        if mid[pos:pos + 4] != b'MTrk':
            raise ValueError('bad track')
        tlen = struct.unpack_from('>I', mid, pos + 4)[0]
        i, end = pos + 8, pos + 8 + tlen
        pos = end
        tick = 0
        status = 0
        while i < end:
            dt, i = read_varlen(mid, i)
            tick += dt
            b = mid[i]
            if b == 0xFF:
                typ = mid[i + 1]
                ln, j = read_varlen(mid, i + 2)
                if typ == 0x51 and ln == 3:
                    events.append((tick, order, 'tempo', 0, int.from_bytes(mid[j:j + 3], 'big'), 0))
                    order += 1
                i = j + ln
                if typ == 0x2F:
                    break
                continue
            if b in (0xF0, 0xF7):
                ln, j = read_varlen(mid, i + 1)
                i = j + ln
                continue
            if b & 0x80:
                status = b
                i += 1
            hi, ch = status & 0xF0, status & 0x0F
            if hi in (0xC0, 0xD0):
                a = mid[i]
                i += 1
                c = 0
            else:
                a, c = mid[i], mid[i + 1]
                i += 2
            events.append((tick, order, hi, ch, a, c))
            order += 1
    return events, division


MUS_CTRL = {0: 1, 1: 2, 7: 3, 10: 4, 11: 5, 91: 6, 93: 7, 64: 8, 67: 9}   # MIDI -> MUS
MUS_SYS = {120: 10, 123: 11, 126: 12, 127: 13, 121: 14}


def parse_mus(mus):
    """MUS lump -> the same event list as parse_midi (140 ticks a second)."""
    if mus[:4] != b'MUS\x1a':
        raise ValueError('not MUS')
    start = struct.unpack_from('<H', mus, 6)[0]
    ctrl = {v: k for k, v in MUS_CTRL.items()}
    sysm = {v: k for k, v in MUS_SYS.items()}
    vel = [100] * 16
    events = [(0, 0, 'tempo', 0, 1000000, 0)]
    i, tick, order = start, 0, 1
    while i < len(mus):
        b = mus[i]
        i += 1
        typ, ch = (b >> 4) & 7, b & 15
        mch = 9 if ch == 15 else (15 if ch == 9 else ch)
        if typ == 0:
            events.append((tick, order, 0x80, mch, mus[i] & 127, 0))
            i += 1
        elif typ == 1:
            n = mus[i]
            i += 1
            if n & 0x80:
                vel[ch] = mus[i] & 127
                i += 1
            events.append((tick, order, 0x90, mch, n & 127, vel[ch] or 1))
        elif typ == 2:
            v = mus[i] << 6
            i += 1
            events.append((tick, order, 0xE0, mch, v & 127, v >> 7))
        elif typ == 3:
            if mus[i] in sysm:
                events.append((tick, order, 0xB0, mch, sysm[mus[i]], 0))
            i += 1
        elif typ == 4:
            c, v = mus[i], mus[i + 1]
            i += 2
            if c == 0:
                events.append((tick, order, 0xC0, mch, v & 127, 0))
            elif c in ctrl:
                events.append((tick, order, 0xB0, mch, ctrl[c], v & 127))
        elif typ == 6:
            break
        else:
            raise ValueError(f'MUS event type {typ}')
        order += 1
        if b & 0x80:
            d, i = read_varlen(mus, i)
            tick += d
    return events, 140


# what whd_gen's MUSX format and the device's player take
MUS_MAX_NOTES = 22          # at once, all channels (MUSX_NOTE_LIMIT is 24)
MUS_MAX_CHANNEL_NOTES = 14  # at once on one channel (release distance < 16)


def events_to_mus(events, division):
    """Events from parse_midi/parse_mus -> a MUS lump whd_gen accepts: each
    note released once after it starts, at most MUS_MAX_NOTES sounding (the
    oldest note on the channel is let go first), under 128 events a tick,
    no channel without notes."""
    events = sorted(events, key=lambda e: (e[0], e[1]))
    note_channels = {e[3] for e in events if e[2] == 0x90 and e[5] > 0}
    tempo = 500000
    last_tick, last_sec = 0, 0.0
    chmap = {9: 15}
    nextch = [0]
    vol = [-1] * 16
    held = [dict() for _ in range(16)]   # note -> None, oldest first
    state = {}
    out = bytearray()
    last_event_at = [None]
    group = [0]
    pending_last = [0]
    instruments = set()

    def mus_channel(ch):
        if ch not in chmap:
            if nextch[0] >= 15:
                return None
            chmap[ch] = nextch[0]
            nextch[0] += 1
        return chmap[ch]

    def emit(at, data):
        last = last_event_at[0]
        if last is None:
            group[0] = 1
        else:
            at = max(at, last)
            if at == last:
                group[0] += 1
                if group[0] >= 128:
                    at += 1
            if at != last:
                group[0] = 1
            delay = at - last
            if delay > 0:
                out[pending_last[0]] |= 0x80
                v = []
                while True:
                    v.append(delay & 0x7f)
                    delay >>= 7
                    if not delay:
                        break
                for k in range(len(v) - 1, -1, -1):
                    out.append(v[k] | (0x80 if k else 0))
        pending_last[0] = len(out)
        out.extend(data)
        last_event_at[0] = at

    def release(at, m, n):
        del held[m][n]
        emit(at, bytes([0x00 | m, n]))

    for tick, _, kind, ch, a, c in events:
        sec = last_sec + (tick - last_tick) * tempo / 1e6 / division
        last_tick, last_sec = tick, sec
        if kind == 'tempo':
            tempo = a
            continue
        at = int(round(sec * 140))
        if ch not in note_channels:
            continue
        m = mus_channel(ch)
        if m is None:
            continue
        if kind == 0x90 and c > 0:
            if a in held[m]:
                release(at, m, a)
            if len(held[m]) >= MUS_MAX_CHANNEL_NOTES:
                release(at, m, next(iter(held[m])))
            if sum(len(h) for h in held) >= MUS_MAX_NOTES:
                # let go of the oldest note: this channel's, else the busiest
                k = m if held[m] else max(range(16), key=lambda x: len(held[x]))
                release(at, k, next(iter(held[k])))
            held[m][a] = None
            if c != vol[m]:
                vol[m] = c
                emit(at, bytes([0x10 | m, a | 0x80, c]))
            else:
                emit(at, bytes([0x10 | m, a]))
        elif kind == 0x80 or (kind == 0x90 and c == 0):
            if a in held[m]:
                release(at, m, a)
        elif kind == 0xE0:
            bend = ((c << 7) | a) >> 6
            if state.get((m, 'bend'), 128) != bend:
                state[(m, 'bend')] = bend
                emit(at, bytes([0x20 | m, bend]))
        elif kind == 0xC0:
            instruments.add(a if m != 15 else 0)
            if state.get((m, 'prog')) != a:
                state[(m, 'prog')] = a
                emit(at, bytes([0x40 | m, 0, a]))
        elif kind == 0xB0:
            if a in (120, 123):
                # "all notes off": release each held note instead, so every
                # press has exactly one release (whd_gen's encoder counts them)
                for k in list(held[m]):
                    release(at, m, k)
            elif a in MUS_SYS:
                emit(at, bytes([0x30 | m, MUS_SYS[a]]))
            elif a in MUS_CTRL:
                if state.get((m, a)) != c:  # skip repeats of the same value
                    state[(m, a)] = c
                    emit(at, bytes([0x40 | m, MUS_CTRL[a], min(c, 127)]))
    end = last_event_at[0] or 0
    for m in range(16):
        for k in list(held[m]):
            release(end, m, k)
    emit(end, bytes([0x60]))
    instr = sorted(instruments)
    # whd_gen ignores scoreLen; keep it in range for very long songs
    head = struct.pack('<4sHHHHHH', b'MUS\x1a', min(len(out), 0xFFFF), 16 + 2 * len(instr),
                       min(nextch[0], 15), 1 if 15 in chmap.values() else 0, len(instr), 0)
    head += b''.join(struct.pack('<H', x) for x in instr)
    return head + bytes(out)


def midi_to_mus(mid):
    """Convert a standard MIDI file (format 0 or 1) to Doom's MUS format."""
    return events_to_mus(*parse_midi(mid))


def mus_problem(mus):
    """Why whd_gen would reject this MUS lump, or None."""
    try:
        events, _ = parse_mus(mus)
    except (ValueError, IndexError, struct.error) as e:
        return f'damaged ({e})'
    held = [set() for _ in range(16)]
    noted = set()
    used = set()
    group, last = 0, None
    for tick, _, kind, ch, a, c in events:
        if kind == 'tempo':
            continue
        group = group + 1 if tick == last else 1
        last = tick
        if group >= 128:
            return 'too many events at one moment'
        used.add(ch)
        if kind == 0x90:
            noted.add(ch)
            if a in held[ch]:
                return 'a note started twice without being released'
            held[ch].add(a)
            if len(held[ch]) > MUS_MAX_CHANNEL_NOTES + 1 or sum(map(len, held)) > MUS_MAX_NOTES + 2:
                return 'too many notes at once'
        elif kind == 0x80:
            if a not in held[ch]:
                return 'a note released that was not playing'
            held[ch].discard(a)
    if used - noted:
        return 'a channel with no notes'
    return None


SILENT_MUS = struct.pack('<4sHHHHHH', b'MUS\x1a', 1, 16, 0, 0, 0, 0) + b'\x60'


def wav_to_dmx(wav):
    """PCM WAV (8/16 bit, mono or stereo) -> Doom's DMX sound lump."""
    if wav[:4] != b'RIFF' or wav[8:12] != b'WAVE':
        raise ValueError('not WAV')
    i = 12
    fmt = data = None
    while i + 8 <= len(wav):
        cid, ln = wav[i:i + 4], struct.unpack_from('<I', wav, i + 4)[0]
        if cid == b'fmt ':
            fmt = struct.unpack_from('<HHIIHH', wav, i + 8)
        elif cid == b'data':
            data = wav[i + 8:i + 8 + ln]
        i += 8 + ln + (ln & 1)
    # PCM, or WAVE_FORMAT_EXTENSIBLE holding PCM
    pcm = fmt and (fmt[0] == 1 or (fmt[0] == 0xFFFE and wav.find(b'\x01\x00\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa') > 0))
    if not pcm or data is None or fmt[5] not in (8, 16):
        raise ValueError('unsupported WAV')
    chans, rate, bits = fmt[1], fmt[2], fmt[5]
    step = chans * bits // 8
    samples = bytearray()
    for k in range(0, len(data) - step + 1, step):
        if bits == 8:
            s = data[k]
        else:
            s = (struct.unpack_from('<h', data, k)[0] >> 8) + 128
        samples.append(s)
    if rate > 22050 and samples:
        # resample to 22050 Hz, averaging the samples each output covers
        n = len(samples) * 22050 // rate
        res = bytearray()
        for k in range(n):
            a0, a1 = k * rate // 22050, max((k + 1) * rate // 22050, k * rate // 22050 + 1)
            chunk = samples[a0:a1]
            res.append(sum(chunk) // len(chunk))
        samples, rate = res, 22050
    return struct.pack('<HHI', 3, rate, len(samples) + 32) + bytes([samples[0] if samples else 128]) * 16 + \
        bytes(samples) + bytes([samples[-1] if samples else 128]) * 16


def fix_audio(wad, notes):
    for lump in wad.lumps:
        name, data = lump
        if name.startswith('D_') and not data:
            notes.append(f'music {name}: empty; silent')
            lump[1] = SILENT_MUS
        elif name.startswith('D_'):
            if data[:4] == b'MUS\x1a':
                why = mus_problem(data)
                if why is None:
                    continue
                try:
                    lump[1] = events_to_mus(*parse_mus(data))
                    notes.append(f'music {name}: {why}; rewritten for the device')
                    continue
                except (ValueError, IndexError, struct.error) as e:
                    notes.append(f'music {name}: {why} ({e}); silent')
            if data[:4] == b'MThd':
                try:
                    lump[1] = midi_to_mus(data)
                    continue
                except (ValueError, IndexError, struct.error) as e:
                    notes.append(f'music {name}: MIDI could not be converted ({e}); silent')
            else:
                notes.append(f'music {name}: not MUS or MIDI (OGG/MP3/MOD are not supported); silent')
            lump[1] = SILENT_MUS
        elif (name.startswith('DS') or name.startswith('DP')) and data[:4] == b'RIFF':
            try:
                lump[1] = wav_to_dmx(data)
            except (ValueError, struct.error) as e:
                notes.append(f'sound {name}: {e}; left out')
                lump[1] = struct.pack('<HHI', 3, 11025, 32) + bytes([128]) * 32
        elif (name.startswith('DS')) and data[:2] not in (b'\x03\x00',) and data[:4] in (b'OggS', b'fLaC', b'ID3\x03'):
            notes.append(f'sound {name}: OGG/FLAC/MP3 not supported; silent')
            lump[1] = struct.pack('<HHI', 3, 11025, 32) + bytes([128]) * 32


# ----------------------------------------------------------------- build ----

WHD_HINTS = [
    ('Expected MUS track', 'music in a format that could not be converted'),
    ('Expect <256 flats', 'more than 255 floor/ceiling textures (engine limit)'),
    ('node tree', 'a map\'s node tree is too unusual for the compact format: rebuild its nodes with a standard builder (ZenNode, ZokumBSP in vanilla mode)'),
    ('Non standard tree', 'a map\'s node tree is too unusual for the compact format: rebuild its nodes with a standard builder'),
    ('not compatible with super tiny', 'the maps are too complex for the 2 MB format: use --flash-mb 4 or more (a board with more flash)'),
    ('Unable to locate texture', 'a map uses a texture the WADs don\'t define'),
    ('Missing sidedef texture', 'a map uses a texture the WADs don\'t define'),
    ('Missing sector flat', 'a map uses a floor texture the WADs don\'t define'),
    ('block has too many lines', 'a map\'s BLOCKMAP is too big for the engine'),
    ('Texture too tall', 'a texture taller than the engine allows'),
    ('too many local patches', 'a texture made of too many patches'),
    ('missing s_start', 'sprites outside S_START/S_END'),
    ('missing f_start', 'flats outside F_START/F_END'),
    ('Duplicate texture', 'two textures with the same name'),
]


def find_whd_gen(arg):
    for p in [arg, os.path.join(REPO, 'build-native', 'whd', 'whd_gen'),
              os.path.join(REPO, 'build-native', 'src', 'whd_gen', 'whd_gen'), shutil.which('whd_gen')]:
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    raise Problem('whd_gen not found: build it (see README-st7735.md, "Custom WADs") or pass --whd-gen')


def build(args):
    notes = []
    iwad, game, pwads, problems, tiny_problems = check(args.iwad, args.pwads, notes)
    if problems:
        raise Problem('these WADs cannot run on RP2040 Doom:\n  - ' + '\n  - '.join(problems))
    for p, w in pwads:
        merge(iwad, w)
    fix_audio(iwad, notes)
    flash = args.flash_mb * 1024 * 1024
    target = 'tiny' if args.flash_mb <= 2 and not args.nost else 'nost'
    if target == 'tiny' and tiny_problems:
        raise Problem('these WADs need the larger format (a board with more than 2 MB of '
                      'flash):\n  - ' + '\n  - '.join(tiny_problems))
    tname, addr, ext = TARGETS[target]
    doom = args.doom or os.path.join(REPO, 'build-st', 'src', tname + '.uf2')
    if not os.path.isfile(doom):
        raise Problem(f'{doom} not found: build the {tname} target first, or pass --doom')
    whd_gen = find_whd_gen(args.whd_gen)
    with tempfile.TemporaryDirectory() as tmp:
        # whd_gen stores the file name. The device takes the game (Doom,
        # Doom II, TNT, Plutonia, Freedoom) from it, so a known IWAD keeps
        # its name; the save folder (SAVES/<4 letters><checksum>) still
        # differs for every mod through the checksum.
        base = os.path.basename(args.iwad).lower()
        if base in IWAD_NAMES:
            wadname = base
        else:
            stem = os.path.splitext(os.path.basename(args.output))[0]
            wadname = (''.join(c for c in stem if c.isascii() and c.isalnum())[:8] or 'GAME') + '.wad'
        merged = os.path.join(tmp, wadname)
        iwad.write(merged)
        out = os.path.join(tmp, 'game.' + ext)
        cmd = [whd_gen, merged, out] + (['-no-super-tiny'] if ext == 'whd' else [])
        print('converting with whd_gen (this takes a minute)...')
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode or not os.path.isfile(out):
            text = r.stdout + r.stderr
            last = [l for l in text.strip().splitlines() if l.strip()][-1:] or ['(no output)']
            hint = next((h for k, h in WHD_HINTS if k in text), None)
            raise Problem('whd_gen could not convert it: ' + last[0] + ('\n  meaning: ' + hint if hint else ''))
        size = os.path.getsize(out)
        room = flash - (addr - 0x10000000) - size
        print(f'converted: {size / 1024:.0f} KB, flash {args.flash_mb} MB, '
              f'{max(room, 0) / 1024:.0f} KB left for saved games')
        if room < SAVE_ROOM_MIN:
            need = (addr - 0x10000000 + size + SAVE_ROOM_GOOD) / 1048576
            raise Problem(f'it does not fit: needs a board with at least {need:.1f} MB of flash '
                          f'(this is {args.flash_mb} MB)')
        if room < SAVE_ROOM_GOOD:
            notes.append(f'only {room // 1024} KB of flash left for saved games (they are also on the SD card)')
        if args.keep_whd:
            shutil.copy(out, args.keep_whd)
        pack = os.path.join(HERE, 'make_game_uf2.py')
        r = subprocess.run([sys.executable, pack, args.output, doom, f'{out}@0x{addr:08X}'],
                           capture_output=True, text=True)
        if r.returncode:
            raise Problem('packing failed: ' + (r.stderr or r.stdout).strip())
    print(f'wrote {args.output} ({target} build, WAD at 0x{addr:08X}): copy it to the SD card')
    if target == 'nost':
        print('note: this needs a board with more than 2 MB of flash')
    for n in notes:
        print('note:', n)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('check', help='say whether WADs can work')
    c.add_argument('iwad')
    c.add_argument('pwads', nargs='*')
    b = sub.add_parser('build', help='make a .uf2 for the SD card')
    b.add_argument('iwad')
    b.add_argument('pwads', nargs='*')
    b.add_argument('-o', '--output', required=True, help='e.g. Freedoom.uf2')
    b.add_argument('--flash-mb', type=int, default=2, help="the board's flash size (default 2, a Pico)")
    b.add_argument('--nost', action='store_true', help='use the larger WHD format even on 2 MB')
    b.add_argument('--doom', help='Doom .uf2 built for the loader (default: build-st/src/...)')
    b.add_argument('--whd-gen', help='path of whd_gen')
    b.add_argument('--keep-whd', help='also save the converted WHD/WHX here')
    a = ap.parse_args()
    try:
        if a.cmd == 'check':
            notes = []
            _, game, _, problems, tiny = check(a.iwad, a.pwads, notes)
            print('game:', {'doom2': 'Doom II', 'doom1': 'Doom 1', 'doom1-shareware': 'Doom 1 shareware'}[game])
            for n in notes:
                print('note:', n)
            if problems:
                print('cannot run on RP2040 Doom:')
                for p in problems:
                    print('  -', p)
                return 1
            for t in tiny:
                print('needs more than 2 MB of flash:', t)
            print('no problems found (whd_gen and the flash size are checked by "build")')
            return 0
        build(a)
        return 0
    except Problem as e:
        print('error:', e, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
