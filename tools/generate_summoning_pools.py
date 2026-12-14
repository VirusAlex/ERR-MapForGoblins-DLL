#!/usr/bin/env python3
"""Generate World - Summoning Pools.rows from the maps' SignPool events (effigy + pool id)."""

import sys
import io
import os
import tempfile
import math

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

import config
import rowsink
from pythonnet import load
load('coreclr')
import clr
from System.Reflection import Assembly, BindingFlags
from System import Array, Type as SysType, Object
from System.IO import File as SysFile

asm = Assembly.LoadFrom(str(config.SOULSFORMATS_DLL))
clr.AddReference(str(config.SOULSFORMATS_DLL))
import SoulsFormats


def _safe_unlink(path):
    try:
        os.unlink(path)
    except PermissionError:
        pass


from marker_common import (OUT_DIR, UNDERGROUND_AREAS, DLC_AREAS, OVERWORLD_AREAS,
                             resolve_location_id, resolve_location_id_at)

ERR_MOD_DIR = config.require_err_mod_dir()

_str_type = SysType.GetType('System.String')
_msbe_read = asm.GetType('SoulsFormats.MSBE').GetMethod('Read',
    BindingFlags.Public | BindingFlags.Static | BindingFlags.FlattenHierarchy,
    None, Array[SysType]([_str_type]), None)


def rfb(rm, data, suf='.bin'):
    tmp = os.path.join(tempfile.gettempdir(), str(os.getpid()) + '_mfg_tmp' + suf)
    if hasattr(data, 'ToArray'):
        SysFile.WriteAllBytes(tmp, data.ToArray())
    else:
        SysFile.WriteAllBytes(tmp, data)
    r = rm.Invoke(None, Array[Object]([tmp]))
    _safe_unlink(tmp)
    return r


def _map_files():
    """Every MSB as the game loads it: the profile's own copy, else the base game's."""
    files = {}
    for root in (config.GAME_DIR / 'map' / 'MapStudio', ERR_MOD_DIR / 'map' / 'MapStudio'):
        for p in root.glob('*.msb.dcx'):
            files[p.name] = p                       # the profile's copy wins (read second)
    return [files[n] for n in sorted(files)]


def main():
    # Pools come from the maps, not from SignPuddleParam. An MSB SignPool event names the effigy asset
    # (SignPartName) and the pool id (SignPuddleParamID), and activating that effigy sets the event flag
    # of that id - whatever the param holds. Checked in game 2026-12-09 (vanilla 1.17.1, m10_00 rebuilt
    # as a me3 package):
    #  - the plain effigy set 670130, its event's id;
    #  - with its event's id changed to the pre-renumbering 10000041 - what Convergence 3's maps still
    #    carry for every pool they ship - the effigy activated all the same and set 10000041, not 670131
    #    (common event 6909 converts the old flags to the new ones once per save, so it does not help);
    #  - an effigy moved 38 u still activated its pool where it stood.
    # So the marker goes on the effigy the event names and hides on the event's id. The row's own
    # coordinates are not the effigy's anyway (the base game's DLC pools sit 6-121 u from theirs). A pool
    # whose effigy is gone or disabled is not emitted: there is nothing to activate.
    print("Reading SignPool events...")
    pools, missing = [], []
    for path in _map_files():
        map_name = path.name.replace('.msb.dcx', '')
        parts = map_name.split('_')
        if len(parts) < 4:
            continue
        try:
            msb = rfb(_msbe_read, SoulsFormats.DCX.Decompress(str(path)), '.msb')
        except Exception:
            continue
        events = list(msb.Events.SignPools)
        if not events:
            continue
        assets = {str(a.Name): a for a in msb.Parts.Assets}
        for ev in events:
            flag = int(ev.SignPuddleParamID)
            a = assets.get(str(ev.SignPartName or ''))
            if a is None or int(getattr(a, 'GameEditionDisable', 0) or 0) == 1:
                missing.append(f"{map_name} pool {flag}: effigy {ev.SignPartName} "
                               f"{'not in the map' if a is None else 'disabled (GameEditionDisable)'}")
                continue
            if flag <= 0:
                missing.append(f"{map_name} {a.Name}: event without a pool id")
                continue
            area, gx, gz = int(parts[0][1:]), int(parts[1]), int(parts[2])
            pos = (float(a.Position.X), float(a.Position.Y), float(a.Position.Z))
            # The same effigy in the two versions of a tile (_00 / _10: same asset, same spot), each naming
            # its own id (Convergence 3 / ERTE / Reborn keep the old id in one of them): one marker that
            # hides on either - the game sets the id of the version it loaded. Different effigies at one
            # spot stay separate pools (Convergence 3 stacks all eight of the Haligtree's at one point,
            # each with its own id).
            key = (area, gx, gz if area in (60, 61) else 0)
            dup = next((q for q in pools if q['key'] == key and q['asset'] == str(a.Name)
                        and math.dist(q['pos'], pos) < 1.0), None)
            if dup is not None:
                if flag not in dup['flags']:
                    dup['flags'].append(flag)
                continue
            pools.append({'flags': [flag], 'key': key, 'pos': pos, 'asset': str(a.Name)})
    print(f"  {len(pools)} pools placed on their effigy")
    for m in missing:
        print(f"    not emitted: {m}")
    multi = [p['flags'] for p in pools if len(p['flags']) > 1]
    if multi:
        print(f"  pools with more than one id (hide on any): {multi}")

    deduped = []
    for p in sorted(pools, key=lambda q: min(q['flags'])):  # row order as before: by pool id
        area, x, z = p['key']
        ex, ey, ez = p['pos']
        fl = sorted(p['flags'])
        deduped.append({'rid': fl[0], 'extra': fl[1:2], 'area': area, 'gx': x, 'gz': z,
                        'x': round(ex, 3), 'y': round(ey, 3), 'z': round(ez, 3)})
        if len(fl) > 2:
            print(f"    WARNING: pool {fl} has more ids than disable slots - hides on {fl[:2]} only")

    # Step 5: Generate rows
    sink = rowsink.RowSink()
    row_id = __import__("row_id_registry").base("World - Summoning Pools")  # z-order slot; see row_id_registry
    count = 0
    for pool in deduped:
        area = pool['area']
        gx = pool['gx']
        gz = pool['gz']

        if area in UNDERGROUND_AREAS:
            disp = 'dispMask01'
        elif area in DLC_AREAS:
            disp = 'pad2_0'
        else:
            disp = 'dispMask00'

        fields = {'iconId': __import__("icon_registry").iconid("summoning_pools"), disp: 1, 'areaNo': area}
        if area in OVERWORLD_AREAS or area in DLC_AREAS or gx > 0:
            fields['gridXNo'] = gx
            fields['gridZNo'] = gz
        fields['posX'] = pool['x']
        if pool['y'] != 0:
            fields['posY'] = pool['y']
        fields['posZ'] = pool['z']
        # The pool id of the map's SignPool event is the flag the game sets when the effigy is activated
        # textDisableFlagId1 hides text when pool activated → engine hides icon without text
        if pool['rid'] > 0:
            fields['textDisableFlagId1'] = pool['rid']
        if pool.get('extra'):
            fields['textDisableFlagId3'] = pool['extra'][0]   # the same effigy's id in the other tile version
        fields['textId1'] = 900301690
        map_code = f'm{pool["area"]:02d}_{pool["gx"]:02d}_{pool["gz"]:02d}_00'
        loc_id = resolve_location_id_at(map_code, pool["x"], pool.get("y", 0.0), pool["z"])
        if loc_id > 0:
            fields['textId2'] = loc_id
            if pool['rid'] > 0:
                fields['textDisableFlagId2'] = pool['rid']
        fields['selectMinZoomStep'] = 1
        sink.add(row_id, fields)
        row_id += 1
        count += 1

    out_path = sink.write(OUT_DIR / 'World - Summoning Pools.rows')
    print(f"Written {count} entries to {out_path.name}")


if __name__ == '__main__':
    main()
