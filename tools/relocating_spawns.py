"""Relocating-boss flee-spawns, as an INPUT to the marker generators.

A few vanilla bosses flee their first arena and are killed at a second one (Lansseax today). The
drop is only obtainable at the kill-spawn, but the flee-spawn MSB entity references the same lot, so
the loot generator - which knows nothing about relocating bosses - would place duplicate,
un-collectable loot and rune markers there, and the boss marker at the flee-spawn would clear on the
wrong flag.

This used to be repaired AFTERWARDS: generate_relocating_boss_fix.py read every generated file back,
deleted rows and rewrote lines. That pass is why the pipeline had to keep an editable text
intermediate at all. The detection never needed those files - it comes from boss_list.json plus
EMEVD, both of which exist before any marker is generated - so the list is simply handed to the
generators and the wrong rows are never created.

The detection itself still lives in generate_relocating_boss_fix.py (it needs the game files and
caches its result); this module is the read side.
"""
import json

import config

CACHE = config.PROJECT_DIR / "data" / "relocating_flee_spawns.json"
_cache = None


def load():
    """[{tile: (a, gx, gz), flag, death_flag, part, x, y, z, enemy_id, model}], empty if not detected yet.
    Read once per process: every generator that filters against it would otherwise re-read the same
    file for every row.
    """
    global _cache
    if _cache is None:
        try:
            data = json.loads(CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = []
        _cache = [{**d, "tile": tuple(d["tile"])} for d in data]
    return _cache


def _tile_of(map_name):
    """'m60_37_51_00' -> (60, 37, 51); None for anything else."""
    parts = str(map_name or "").split("_")
    try:
        return int(parts[0][1:]), int(parts[1]), int(parts[2])
    except (IndexError, ValueError):
        return None


def duplicate_drop(rec):
    """True for a loot record dropped by a flee-spawn: the item is not obtainable there.

    By identity, not position: the record's map tile and MSB part (items_database partName) are the
    flee-spawn's own (Lansseax: m60_37_51 c4510_9000). An unrelated marker in the same clearing has
    another part and is left alone.
    """
    tile = _tile_of(rec.get("map"))
    part = str(rec.get("partName") or "")
    return bool(part) and any(s["tile"] == tile and s.get("part") == part for s in load())


def duplicate_piece(item):
    """True for a rune/ember piece record the flee-spawn part drops (its part name or entity id)."""
    tile = _tile_of(item.get("map"))
    name = str(item.get("name") or "").split(" ")[0]
    eid = int(item.get("entity_id") or 0)
    return any(s["tile"] == tile and ((name and s.get("part") == name) or (eid and eid == s.get("death_flag")))
               for s in load())


def boss_marker_for(rec):
    """The flee-spawn a boss_list record stands for, or None: same tile, and its defeat flag is the
    flee-spawn's death flag (= the part's EntityID). A different boss nearby has its own flag."""
    tile = _tile_of(rec.get("map"))
    flag = int(rec.get("clearedEventFlagId") or 0)
    for s in load():
        if s["tile"] == tile and flag and flag == s.get("death_flag"):
            return s
    return None
