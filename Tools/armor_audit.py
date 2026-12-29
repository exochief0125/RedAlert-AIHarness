"""Read-only MO 3.3.6 / VERA 360910b armor regression check. Python 3.10+."""
import argparse
import collections
import json
import math
from pathlib import Path
import re
import struct
import zlib

BASE = 'none flak plate light medium heavy wood steel concrete special_1 special_2'.split()
U64 = struct.Struct('<Q')
VERSE = struct.Struct('<dBBB')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def rules(root):
    # Only read the plain rules entry in the local 3.3.6 MIX, never extract assets.
    raw = (root / 'expandmo99.mix').read_bytes()
    flags, count = struct.unpack_from('<IH', raw)
    require(flags == 0 and count == 30, 'unknown expansion layout')
    for i in range(count):
        key, offset, size = struct.unpack_from('<III', raw, 10 + i*12)
        if key != 0xe8df0937:
            continue
        start = 10 + 12*count + offset
        require(start + size <= len(raw), 'short rules entry')
        ini = collections.defaultdict(dict)
        section = ''
        for line in raw[start:start+size].decode('latin1').splitlines():
            line = line.split(';')[0].strip().lower()
            if line.startswith('[') and line.endswith(']'):
                section = line[1:-1].strip()
            elif '=' in line:
                k, v = line.split('=', 1)
                ini[section][k.strip()] = v.strip()
        require(len(ini['armortypes']) == 238, 'not MO 3.3.6 rules')
        return ini
    raise ValueError('missing rulesmo.ini')


def string(value):
    v = value.encode('ascii')
    return U64.pack(len(v)) + v


def catalog(save, types):
    # ArmorCatalog / ArmorDefinition, including the parent and evaluated fallback.
    names = BASE + list(types)
    pos = save.index(U64.pack(len(names)) + string('none') + b'\0' + VERSE.pack(1.,1,1,1) + string('flak')) + 8
    for name in names:
        length, = U64.unpack_from(save, pos)
        pos += 8
        require(save[pos:pos+length].decode('ascii').lower() == name, 'armor order: ' + name)
        pos += length
        present = save[pos]
        pos += 1
        parent = None
        if present:
            parent, = struct.unpack_from('<I', save, pos)
            pos += 4
        default = types.get(name)
        require(parent == (names.index(default) if default in names else None), 'inheritance: ' + name)
        pos += VERSE.size
    return names


def number(text):
    return float(text.rstrip('%')) / (100 if text.endswith('%') else 1)


def scenario_changes(root, save, stem, buildings):
    # Map layers supersede the root. For these campaign tests read the actual
    # mission from the highest-priority local expansion, not the snapshot's armor.
    name = stem.upper()+'.MAP'
    require(string(name) in save[:4096], 'snapshot name must match its mission')
    key = name.encode('ascii')
    r = len(key) % 4
    if r:
        key += bytes([r]) + bytes([key[-r]]) * (3-r)
    wanted = zlib.crc32(key)
    for path in sorted(root.glob('expandmo9?.mix'), reverse=True):
        with path.open('rb') as f:
            flags, n, _ = struct.unpack('<IHI', f.read(10))
            require(flags == 0, 'unexpected archive type')
            for k, o, size in struct.iter_unpack('<III', f.read(12*n)):
                if k != wanted:
                    continue
                require(size <= 16_000_000, 'invalid scenario size')
                f.seek(10 + 12*n + o)
                raw = f.read(size)
                require(len(raw) == size, 'truncated scenario')
                changes = {}
                section = ''
                for line in raw.decode('latin1').splitlines():
                    line = line.split(';')[0].strip().lower()
                    if line.startswith('[') and line.endswith(']'):
                        section = line[1:-1].strip()
                    elif section in buildings and line.partition('=')[0].strip() == 'armor':
                        changes[section] = line.partition('=')[2].strip()
                return changes
    raise ValueError('scenario unavailable: '+name)


def expected_values(row, types):
    values = dict.fromkeys(BASE, 1.)
    if 'verses' in row:
        values.update(zip(BASE, map(number, row['verses'].split(',')), strict=True))
    for name in BASE + list(types):
        key = 'versus.' + name
        if key in row:
            values[name] = number(row[key])
        elif name in types:
            parent = types[name]
            values[name] = values[parent] if parent in values else (0. if parent in types else number(parent))
    return values


def inspect(root, path):
    ini = rules(root)
    save = path.read_bytes()
    require(save.startswith(b'VERA20K\0\x02\0\0\0'), 'expected uncompressed 0.5.2 campaign snapshot')
    names = catalog(save, ini['armortypes'])
    # Probe only serialized ProcessedType records bounded by adjacent type headers.
    # Reject unfamiliar builds and ambiguous records. Never write a save.
    hdr = rb'([\x01-\x20]\0{7})([A-Za-z0-9_.\-]{1,32}?)\1\2(?=.{2}\0{6}[\x01-\x7f]\0{7})'
    records = [(m.start(), m[2].decode().lower()) for m in re.finditer(hdr, save, re.S)
               if len(m[2]) == m[1][0]]
    # Between curtain_modifiers and the default non-particle state.
    armor_field = re.compile(rb'.{16}(.{4})\x00\x05\0{14}\x05\0{6}\x01\x01\xff{4}', re.S)
    buildings = {k: ini[k].get('armor') for k in ini['buildingtypes'].values()
                 if ini[k].get('armor') in ini['armortypes']}
    changes = scenario_changes(root, save, path.stem, buildings)
    buildings.update(changes)
    building_start = save.index(string('GACNST') * 2)
    bound = {}
    vectors = {}
    vector = b'\x01' + U64.pack(len(names))
    failures = []
    flags_checked = 0
    for (p, obj), (end, _) in zip(records, records[1:]):
        if p >= building_start and obj in buildings:
            fields = list(armor_field.finditer(save, p, end))
            require(len(fields) == 1 and obj not in bound, 'ambiguous building record ' + obj)
            idx, = struct.unpack('<I', fields[0][1])
            bound[obj] = names[idx]
            if bound[obj] != buildings[obj]:
                failures.append([obj, buildings[obj], bound[obj]])
        pos = save.find(vector, p, end)
        if pos < 0 or pos + len(vector) + VERSE.size * len(names) > end:
            continue
        rows = list(VERSE.iter_unpack(save[pos+len(vector):pos+len(vector)+VERSE.size*len(names)]))
        if not all(max(v[1:]) <= 1 and math.isfinite(v[0]) for v in rows):
            continue
        if obj not in ini or 'verses' not in ini[obj]:
            continue
        require(obj not in vectors, 'ambiguous warhead ' + obj)
        actual = dict(zip(names, rows))
        vectors[obj] = actual
        for key, want in expected_values(ini[obj], ini['armortypes']).items():
            found = actual[key][0]
            if not math.isclose(want, found, abs_tol=1e-12):
                failures.append([obj, key, want, found])
            for index, switch in enumerate(('forcefire','retaliate','passiveacquire'), 1):
                flag = 'versus.' + key + '.' + switch
                if flag in ini[obj]:
                    flags_checked += 1
                    if actual[key][index] != (ini[obj][flag] in ('yes', 'true', '1')):
                        failures.append([obj,flag,ini[obj][flag],actual[key][index]])
    require(len(bound) == len(buildings) == 1053, 'building coverage: %d/%d' % (len(bound),len(buildings)))
    require(len(vectors) == 729 and 'ap' in vectors, 'unexpected warhead coverage')
    examples = {}
    for target in ('gacnst','gapowr','gaweap','gawall'):
        armor = bound[target]
        factor = vectors['ap'][armor][0]
        examples[target] = dict(armor=armor, armor_id=names.index(armor), multiplier=factor,
                                predicted_center_damage_120mm=math.trunc(int(ini['120mm']['damage'])*factor))
    return dict(snapshot=path.name, armor_types=len(names), buildings=len(bound), warheads=len(vectors),
                pairs=len(names)*len(vectors), explicit_flags=flags_checked, examples=examples,
                mission_armor_overrides=changes, deviations=len(failures), details=failures[:25])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('save', type=Path)
    args = parser.parse_args()
    report = inspect(args.root, args.save)
    print(json.dumps(report, indent=2))
    raise SystemExit(bool(report['deviations']))
