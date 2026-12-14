"""Floors that give way under the player, read off the game data - and the hide flag for anything lying on them.

A map EMEVD event of the shape "the player enters region R -> RequestAssetDestruction(asset) ->
SetEventFlag(F, ON)" is a trap floor: stepping on it breaks it (m10_01 event 10012500 "falling floor",
the pitfalls of m16_00 / m22_00 / m31_xx / m35_00 and the like). A pickup that lies inside R sits on that
floor: it is bait - the player who walks up to it falls - and once F is ON the floor and the pickup's
footing are gone for good. Its marker stays shown until then (the trap is part of the game) and hides on F.

In vanilla 1.17 and ERR 2.3.10.1 the pattern matches 6 / 7 events and exactly one pickup lies inside any
of their regions: the Nascent Butterfly AEG099_800_9000 at the Chapel of Anticipation (m10_01, flag
10010500). Nothing is listed here, so a data change that moves a pickup onto - or off - such a floor is
followed by itself.
"""
import math
import os
import struct
import tempfile

import config

_cache = {}
_readers = {}


def _reader(kind):
    if kind not in _readers:
        from pythonnet import load
        load('coreclr')
        import clr
        clr.AddReference(str(config.SOULSFORMATS_DLL))
        from System import Array, Type as SysType
        from System.Reflection import Assembly, BindingFlags
        asm = Assembly.LoadFrom(str(config.SOULSFORMATS_DLL))
        name = {'emevd': 'SoulsFormats.EMEVD', 'msb': 'SoulsFormats.MSBE'}[kind]
        _readers[kind] = asm.GetType(name).GetMethod(
            'Read', BindingFlags.Public | BindingFlags.Static | BindingFlags.FlattenHierarchy,
            None, Array[SysType]([SysType.GetType('System.String')]), None)
    return _readers[kind]


def _game_file(*parts):
    """The file as the game would load it: the profile's own copy, else the base game's."""
    for root in (config.require_err_mod_dir(), config.GAME_DIR):
        if root:
            p = root.joinpath(*parts)
            if p.exists():
                return p
    return None


def _read(kind, path):
    reader = _reader(kind)              # loads SoulsFormats into the CLR first
    import SoulsFormats
    from System import Array, Object
    from System.IO import File as SysFile
    tmp = os.path.join(tempfile.gettempdir(), f'{os.getpid()}_collapse.{kind}')
    SysFile.WriteAllBytes(tmp, SoulsFormats.DCX.Decompress(str(path)).ToArray())
    try:
        return reader.Invoke(None, Array[Object]([tmp]))
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _traps(map_name):
    """[(region centre x,y,z, horizontal reach, height, flag)] of the map's trap floors."""
    if map_name in _cache:
        return _cache[map_name]
    out = []
    ev_path = _game_file('event', f'{map_name}.emevd.dcx')
    if ev_path is not None:
        found = []
        for ev in _read('emevd', ev_path).Events:
            regions, destroys, flags = set(), False, set()
            for ins in ev.Instructions:
                bank, iid, a = int(ins.Bank), int(ins.ID), bytes(ins.ArgData)
                if bank == 3 and iid == 2 and len(a) >= 12:          # IF In/Outside Area
                    entity, area = struct.unpack_from('<II', a, 4)
                    if entity == 10000:                               # the player
                        regions.add(area)
                elif bank == 2005 and iid == 1:                       # Request Asset Destruction
                    destroys = True
                elif bank == 2003 and iid == 66 and len(a) >= 9:      # Set Event Flag (type, id, state)
                    _, flag, state = struct.unpack_from('<IIB', a, 0)
                    if state == 1:
                        flags.add(flag)
            if regions and destroys and len(flags) == 1:
                found.append((regions, next(iter(flags))))
        if found:
            msb_path = _game_file('map', 'MapStudio', f'{map_name}.msb.dcx')
            if msb_path is not None:
                by_id = {int(r.EntityID): r for r in _read('msb', msb_path).Regions.GetEntries()
                         if int(r.EntityID)}
                for regions, flag in found:
                    for rid in regions:
                        r = by_id.get(rid)
                        if r is None:
                            continue
                        sh, p = r.Shape, r.Position
                        reach = float(getattr(sh, 'Radius', 0) or 0)
                        if hasattr(sh, 'Width'):
                            reach = max(reach, math.hypot(float(sh.Width), float(sh.Depth)) / 2)
                        height = float(getattr(sh, 'Height', 2) or 2)
                        out.append((float(p.X), float(p.Y), float(p.Z), reach, height, flag))
    _cache[map_name] = out
    return out


def collapse_flag(map_name, x, y, z):
    """The flag of the trap floor a pickup at (x, y, z) lies on, else 0."""
    for cx, cy, cz, reach, height, flag in _traps(map_name):
        if math.hypot(x - cx, z - cz) <= reach + 0.5 and cy - 1.5 <= y <= cy + height + 1.5:
            return flag
    return 0
