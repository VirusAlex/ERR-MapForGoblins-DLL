"""Enemies that can never wake up, read off the game data itself - no list to maintain.

Outside the open world (m60 / m61), an enemy is only ever activated by the collision its MSB placement
names (Enemy.CollisionPartName): the player standing on that collision is what brings it to life. With the
field empty the character is loaded and never updated - no animation runs, its TAE never fires, its AI never
thinks. For one that just stands there that would go unnoticed. It is decisive for one the map's own EMEVD
parks in a special standby (the common_func 【共通】特殊待機 templates below, X0 = its entity id): those wait
hidden - buried, clinging to a ceiling - for a wake check that needs the character's own update (90005211,
for one, requires SpEffect 5080, which only the standby animation's TAE applies). Such an enemy stays hidden
for good, and a marker on its drops or its kill points at nothing.

Verified in game 2026-12-09 (game rig on 1.17.1, its `chr` probe: an empty TimeAct queue and activation flags
94 08 00 00 01 40 with the player 2-3 m away, while same-model neighbours with a collision animate): vanilla
m35_00 c4191_9007 (the Shunning-Grounds scarab), m15_00 c3451_9002 and m12_05 c3470_9012 - the only three of
~1500 special-standby enemies outside the open world without a collision. ERR 2.3.10.1 gives c3451_9002 a
collision, and the rule lets it back in by itself; the others come back the same way the day their placement
gets one.

The open world is left out on purpose: it activates characters without collisions (about 19,000 of its enemy
placements have none).
"""
import os
import struct
import tempfile

import config

STANDBY_TEMPLATES = frozenset((
    90005200,  # special standby - area
    90005201,  # special standby - distance
    90005210,  # special standby - area + distance
    90005211,  # special standby - area / distance
    90005213,  # special standby - area / distance, ver. 2
    90005220,  # special standby - combat state
    90005221,  # special standby - damage
))

_standby_cache = {}
_reader = None
_names = []


def _emevd_reader():
    global _reader
    if _reader is None:
        from pythonnet import load
        load('coreclr')
        import clr
        clr.AddReference(str(config.SOULSFORMATS_DLL))
        from System import Array, Type as SysType
        from System.Reflection import Assembly, BindingFlags
        asm = Assembly.LoadFrom(str(config.SOULSFORMATS_DLL))
        _reader = asm.GetType('SoulsFormats.EMEVD').GetMethod(
            'Read', BindingFlags.Public | BindingFlags.Static | BindingFlags.FlattenHierarchy,
            None, Array[SysType]([SysType.GetType('System.String')]), None)
    return _reader


def _event_file(map_name):
    """The map's EMEVD as the game would load it: the profile's own copy, else the base game's."""
    for root in (config.require_err_mod_dir(), config.GAME_DIR):
        if root:
            p = root / 'event' / f'{map_name}.emevd.dcx'
            if p.exists():
                return p
    return None


def standby_entities(map_name):
    """Entity ids the map's EMEVD hands to a special-standby template as X0."""
    if map_name in _standby_cache:
        return _standby_cache[map_name]
    out = set()
    path = _event_file(map_name)
    if path is not None:
        reader = _emevd_reader()        # loads SoulsFormats into the CLR first
        import SoulsFormats
        from System import Array, Object
        from System.IO import File as SysFile
        tmp = os.path.join(tempfile.gettempdir(), f'{os.getpid()}_dormant.emevd')
        SysFile.WriteAllBytes(tmp, SoulsFormats.DCX.Decompress(str(path)).ToArray())
        try:
            em = reader.Invoke(None, Array[Object]([tmp]))
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        for ev in em.Events:
            for ins in ev.Instructions:
                # InitializeEvent (2000:0) / InitializeCommonEvent (2000:6): slot, event id, then X0.
                if int(ins.Bank) != 2000 or int(ins.ID) not in (0, 6):
                    continue
                args = bytes(ins.ArgData)
                if len(args) >= 12 and struct.unpack_from('<I', args, 4)[0] in STANDBY_TEMPLATES:
                    out.add(struct.unpack_from('<I', args, 8)[0])
    _standby_cache[map_name] = out
    return out


def is_dormant(map_name, part):
    """True for an MSB Enemy part that can never wake up (see the module docstring)."""
    if map_name.startswith(('m60', 'm61')):
        return False
    if str(getattr(part, 'CollisionPartName', '') or ''):
        return False
    eid = int(getattr(part, 'EntityID', 0) or 0)
    if not eid or eid not in standby_entities(map_name):
        return False
    name = f'{map_name} {part.Name} (entity {eid})'
    if name not in _names:
        _names.append(name)
    return True


def report(prefix='  '):
    """One log line per dormant enemy met so far."""
    for n in _names:
        print(f'{prefix}never wakes (no collision, parked in a special standby): {n}')
