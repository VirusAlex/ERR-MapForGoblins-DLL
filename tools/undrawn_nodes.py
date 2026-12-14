"""Gathering nodes the game never activates where they lie: the floor under them does not draw their group.

Inside a legacy dungeon an asset is drawn - and a gathering node is active, so it can be picked - only while the
collision the player stands on shows the asset's draw group (MSB: the collision's DisplayDataStruct.DrawGroups lists
the groups it shows, the asset's DisplayDataStruct.DrawGroups the groups it belongs to). A node placed in a group the
floor under it does not show is invisible and inert to anyone standing next to it, and the floors that do show its
group are out of reach of it. Its marker points at nothing.

Which collision is the floor under a point is a fact of the collision meshes, which our tools do not read, so that is
the one thing written down here, per node, from an in-game check. Everything else is re-read from the profile's own
MSB on every build: the rule applies only while the node is still at that spot and its draw groups and the floor's
shown groups are still disjoint. The day either one is changed, the rule steps aside by itself (with a warning).

Verified in game 2026-12-09 (vanilla 1.17.1, game rig `geom` probe: CSWorldGeomIns +0x263 bit0 is set while the
instance's draw group is shown): m12_05 AEG099_820_9002, a Golden Centipede on the upper terrace of the Mohgwyn
Dynasty Mausoleum. Its draw group is 43, the group of the Mausoleum Entrance level 58 m below; the terrace floor
h005900 shows 44, 45, 55, 58, 59, 60. Standing on the node and at every point 2.5 m around it the instance stayed
inactive and no gather prompt appeared; on the Entrance floor (shows 43) it turned active. The two other centipedes
of the map (9000, 9001) gave the prompt and the item. ERR 2.3.10.1 has the same placement and groups.
"""
import math

from collapsing_floors import _game_file, _read

# (map, node) -> (the collision under it, the node's MSB position when that was checked)
FLOORS = {
    ('m12_05_00_00', 'AEG099_820_9002'): ('h005900', (1670.706, -558.489, 1204.269)),
}

_msbs = {}
_warned = set()
_names = []


def _bits(arr):
    return frozenset(i * 32 + b for i, w in enumerate(arr) for b in range(32) if (int(w) & 0xFFFFFFFF) >> b & 1)


def _warn(key, why):
    if key not in _warned:
        _warned.add(key)
        print(f'  [undrawn] WARNING: {key[0]} {key[1]}: {why} - rule skipped')


def never_active(map_name, node_name):
    """True for a gathering node whose floor never draws it (see the module docstring)."""
    key = (map_name, str(node_name).split(' {')[0])
    if key not in FLOORS:
        return False
    floor, (x, y, z) = FLOORS[key]
    if map_name not in _msbs:
        path = _game_file('map', 'MapStudio', f'{map_name}.msb.dcx')
        _msbs[map_name] = _read('msb', path) if path is not None else None
    msb = _msbs[map_name]
    if msb is None:
        _warn(key, 'no MSB')
        return False
    node = next((a for a in msb.Parts.Assets if str(a.Name) == key[1]), None)
    coll = next((c for c in msb.Parts.Collisions if str(c.Name) == floor), None)
    if node is None or coll is None:
        _warn(key, f'{"node" if node is None else floor} not in the MSB')
        return False
    p = node.Position
    if math.dist((float(p.X), float(p.Y), float(p.Z)), (x, y, z)) > 0.5:
        _warn(key, 'the node has moved')
        return False
    groups, shown = _bits(node.DisplayDataStruct.DrawGroups), _bits(coll.DisplayDataStruct.DrawGroups)
    if not groups or groups & shown:
        _warn(key, f'{floor} now shows its draw group')
        return False
    line = f'{map_name} {key[1]} (draw groups {sorted(groups)}, floor {floor} shows {sorted(shown)})'
    if line not in _names:
        _names.append(line)
    return True


def report(prefix='  '):
    """One log line per node the rule took out."""
    for n in _names:
        print(f'{prefix}never active, its floor does not draw it: {n}')
