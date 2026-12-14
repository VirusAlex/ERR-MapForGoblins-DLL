#!/usr/bin/env python3
"""
Generate the Material Nodes .rows files from MSB gathering nodes.

Scans all_gathering_nodes_final.json for one-time pickup nodes
(isEnableRepick=True AND isHiddenOnRepick=True) and generates
WorldMapPointParam marker rows, split by the item the node gives:
  Loot - Material Nodes (Smithing Stones).rows - every smithing stone / scadushard node
  Loot - Material Nodes (Gloveworts).rows      - Grave / Ghost glovewort nodes, Great ones too
  Loot - Material Nodes.rows                    - every other node
Each file gets its own _slots.json (geom tracking).

Output: data/<profile>/rows_generated/
"""

import json
import os
import sys
from pathlib import Path
import config
import rowsink
import world_variants
from marker_common import (UNDERGROUND_AREAS, DLC_AREAS, OVERWORLD_AREAS,
                             resolve_location_id, resolve_location_id_at, is_dlc_plane)
from unreachable import is_unreachable_in_err
from collapsing_floors import collapse_flag
from undrawn_nodes import never_active, report as report_undrawn

NO_GEOM_SLOT = -32768   # generated::kNoGeomSlot: the row has no part to track

# Row file per node item. Smithing stones are goods 10100-10200 (Smithing Stone [1-8], Ancient
# Dragon, Somber [1-9], Smithing / Somber Scadushard); gloveworts are 10900-10919 (Grave and Ghost
# [1-9] plus the two Great ones). Players turn the stone and glovewort nodes on separately from the
# rest - with plain Material Nodes off, these upgrade materials used to vanish with them.
CAT_OTHER = "Loot - Material Nodes"
CAT_SMITHING = "Loot - Material Nodes (Smithing Stones)"
CAT_GLOVEWORTS = "Loot - Material Nodes (Gloveworts)"
CAT_SLUG = {CAT_OTHER: "material_nodes", CAT_SMITHING: "material_nodes_smithing",
            CAT_GLOVEWORTS: "material_nodes_gloveworts"}


def category_for(goods_id):
    if 10100 <= goods_id <= 10200:
        return CAT_SMITHING
    if 10900 <= goods_id <= 10919:
        return CAT_GLOVEWORTS
    return CAT_OTHER


def main():
    data_dir = config.DATA_DIR          # data/ or data/vanilla/ per profile
    out_dir = data_dir / "rows_generated"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Load mappings
    with open(data_dir / "aeg099_item_mapping.json") as f:
        aeg099 = json.load(f)
    with open(data_dir / "aeg463_item_mapping.json") as f:
        aeg463 = json.load(f)
    with open(data_dir / "all_gathering_nodes_final.json") as f:
        all_nodes = json.load(f)

    # ERR-specific per-instance collection flags extracted from EMEVD.
    # Only the `by_tile_entity` path is trusted: it's derived from actual
    # EMEVD instructions that wire a tile+EntityID pair to a specific
    # collection flag. The old `by_name_suffix` fallback was a naive
    # heuristic that reused any tile's flag for every node with a matching
    # name suffix - producing phantom flags pointing at the wrong tile.
    # Nodes with entity_id=0 (no EMEVD binding) fall back to runtime-only
    # hiding via collected::refresh(), same as Rune/Ember Pieces.
    gn_flags_path = data_dir / "gathering_node_flags.json"
    if gn_flags_path.exists():
        with open(gn_flags_path) as f:
            gn_flags_data = json.load(f)
        gn_flags_by_tile = gn_flags_data.get("by_tile_entity", {})
    else:
        gn_flags_by_tile = {}

    # One-time models: isEnableRepick=True AND isHiddenOnRepick=True.
    # AEG099_821 (Rune Piece) and AEG099_822 (Ember Piece) also match but are
    # handled by generate_pieces.py - don't double-generate markers.
    PIECES_MODELS = {"AEG099_821", "AEG099_822"}
    onetime_models = {}
    for e in aeg099 + aeg463:
        if e["model"] in PIECES_MODELS:
            continue
        if e.get("isEnableRepick") and e.get("isHiddenOnRepick"):
            onetime_models[e["model"]] = e

    print(f"One-time models: {len(onetime_models)}")

    # Filter nodes
    onetime_nodes = [n for n in all_nodes if n["model"] in onetime_models]
    print(f"One-time nodes in MSBs: {len(onetime_nodes)}")

    # A node in only ONE version of a world-state tile (world_variants.py) gets that version's rule
    # (generate_data, StateShow OnlyWhile*); one in both keeps one marker (the dedup below) - the twins share
    # asset name and InstanceID, and the DLL reads the standing version's collected records.
    variant_only = world_variants.single_variant_tags(onetime_nodes)
    # Deduplicate: the same asset (name) of the same tile at the same coordinates is one physical object
    # (it appears in both MSB versions, _00 and _10, and as ERR's duplicate-named copies). Tile and name
    # are part of the key: open-world coordinates are tile-local, and another asset at the same spot of
    # the other version is a different node with its own collected record (world_variants.py).
    seen_coords = set()
    unique_nodes = []
    dupes = 0
    for n in onetime_nodes:
        key = (n["model"], tuple(n.get("map", "").split("_")[:3]), world_variants._base(n.get("name", "")),
               round(n["x"], 3), round(n["y"], 3), round(n["z"], 3))
        if key in seen_coords:
            dupes += 1
            continue
        seen_coords.add(key)
        unique_nodes.append(n)
    print(f"Deduplicated: {dupes} duplicates removed, {len(unique_nodes)} unique nodes")
    onetime_nodes = unique_nodes

    import row_id_registry
    import icon_registry
    entries = []
    emitted_nodes = []  # node behind entries[i] - same-loop capture for slots.json
    entry_cat = []      # row file of entries[i]
    per_cat = {c: 0 for c in CAT_SLUG}
    excluded_unreachable = 0
    trap_nodes = []
    for n in onetime_nodes:
        # Skip nodes that sit out of reach in ERR (see unreachable.py).
        if is_unreachable_in_err(n.get("map", ""), n.get("name", ""), n.get("y", 0.0)):
            excluded_unreachable += 1
            continue
        # Skip nodes the floor under them never draws, so they never turn active (undrawn_nodes.py).
        if never_active(n.get("map", ""), n.get("name", "")):
            excluded_unreachable += 1
            continue
        area = n["area"]
        info = onetime_models[n["model"]]
        goods_id = info.get("primaryGoodsId", info.get("goodsId", 0))
        if not goods_id or goods_id == 17000:
            continue

        cat = category_for(goods_id)
        entry = {
            "id": row_id_registry.base(cat) + per_cat[cat],  # z-order slot; see row_id_registry
            "iconId": icon_registry.iconid(CAT_SLUG[cat]),
            "areaNo": area,
            "posX": round(n["x"], 3),
            "posY": round(n["y"], 3),
            "posZ": round(n["z"], 3),
            "textId1": goods_id + 500000000,  # offset-encoded to avoid PlaceName collision
            "selectMinZoomStep": 1,
        }
        # Location subtitle for non-overworld maps - nearest-grace lookup
        # (disambiguates stacked dungeon regions like Nokron / Siofra)
        if area not in OVERWORLD_AREAS:
            loc_id = resolve_location_id_at(
                n.get("map", ""), n.get("x", 0.0), n.get("y", 0.0), n.get("z", 0.0))
            if loc_id > 0:
                entry["textId2"] = loc_id

        # ERR per-instance collection flag - hides the marker once the node
        # has been picked even on tiles that are currently unloaded. Only
        # emit the flag when we have a genuine EMEVD-derived mapping for
        # this specific (tile, entity_id); no heuristic fallback. Nodes
        # without a mapping rely on runtime collected::refresh() to hide.
        entity_id = n.get("entity_id", 0)
        if entity_id:
            tile_flags = gn_flags_by_tile.get(n.get("map", ""), {})
            flag = tile_flags.get(str(entity_id))
            if flag:
                entry["textDisableFlagId1"] = flag
                if "textId2" in entry:
                    entry["textDisableFlagId2"] = flag
        # A node lying on a floor that breaks under the player (collapsing_floors.py) is bait: the
        # marker stays, and hides once the floor is gone. Slot 3, which nothing else here uses - the
        # DLL hides a row on ANY of its disable flags.
        trap = collapse_flag(n.get("map", ""), n["x"], n["y"], n["z"])
        if trap:
            entry["textDisableFlagId3"] = trap
            trap_nodes.append(f'{n.get("map", "")} {n.get("name", "")} -> flag {trap}')
        if area in (60, 61):
            entry["gridXNo"] = n["p1"]
            entry["gridZNo"] = n["p2"]
            if area == 61:
                entry["pad2_0"] = 1
            else:
                entry["dispMask00"] = 1
        elif area in UNDERGROUND_AREAS:
            entry["gridXNo"] = n["p1"]
            entry["dispMask01"] = 1
        elif is_dlc_plane(area, n["p1"]):
            entry["gridXNo"] = n["p1"]
            entry["pad2_0"] = 1
        else:
            entry["gridXNo"] = n["p1"]
            entry["dispMask00"] = 1

        per_cat[cat] += 1
        entries.append(entry)
        emitted_nodes.append(n)
        entry_cat.append(cat)

    print(f"Generated {len(entries)} marker rows "
          f"({excluded_unreachable} skipped as unreachable): "
          + ", ".join(f"{c}: {per_cat[c]}" for c in CAT_SLUG))
    for t in trap_nodes:
        print(f"  on a trap floor, hides once it breaks: {t}")
    report_undrawn("  ")

    # Write slots.json for geom tracking. Pair each entry with the node captured in
    # the SAME loop iteration - never reconstruct the list by re-filtering: the loop
    # also skips unreachable nodes, and a re-filter that misses one condition shifts
    # every name/geom_slot after the first exclusion (mislabeled markers + collected-
    # tracking hiding the wrong icon).
    slots = {c: {} for c in CAT_SLUG}
    for entry, node, cat in zip(entries, emitted_nodes, entry_cat):
        # The game keys a node's collected state on (model, InstanceID): geom_slot is the MSB
        # InstanceID - 9000, the number the DLL compares with the live instance's geom_idx and the
        # GEOF record. NOT the number in the part name: it differs from the InstanceID for some
        # parts (vanilla m60_48_36 AEG463_840_9005 is InstanceID 9006), and an overhaul's own parts
        # need not end in one (Convergence's "Plant_0003" is InstanceID 3 - slot -8997, a valid one).
        # The name is kept for the diagnostics, without the SoulsFormats duplicate decoration
        # (" {2}" on ERR's copy-pastes, which are plain "AEG099_931_9006" in game).
        name = node["name"].split(" {")[0]  # e.g. "AEG099_651_9000"
        parts = name.rsplit("_", 1)
        suffix = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else -1
        iid = node.get("instance_id")
        slot = iid - 9000 if isinstance(iid, int) and -32767 <= iid - 9000 <= 32767 else NO_GEOM_SLOT
        slots[cat][str(entry["id"])] = {"geom_slot": slot, "name_suffix": suffix if suffix <= 32767 else -1,
                                        "object_name": name}
        if id(node) in variant_only:
            slots[cat][str(entry["id"])]["variant_only"] = variant_only[id(node)]

    for cat, cat_slots in slots.items():
        slots_path = out_dir / f"{cat}_slots.json"
        with open(slots_path, "w") as f:
            json.dump(cat_slots, f, indent=2)
        print(f"Written {len(cat_slots)} slot entries to {slots_path}")

    # Write the row files
    # The record is rebuilt here rather than handed over as-is: `entries` carries its fields in the
    # order the builder above happened to set them, while the file's order is this loop's. The two
    # differ (id and selectMinZoomStep go in early there, the masks and grid last), so the sink is
    # fed in THIS order - the one every consumer has ever seen.
    sinks = {c: rowsink.RowSink() for c in CAT_SLUG}
    for e, cat in zip(entries, entry_cat):
        fields = {"iconId": e["iconId"]}
        for mask in ("dispMask00", "dispMask01", "pad2_0"):
            if mask in e:
                fields[mask] = e[mask]
        fields["areaNo"] = e["areaNo"]
        for grid in ("gridXNo", "gridZNo"):
            if grid in e:
                fields[grid] = e[grid]
        fields["posX"] = e["posX"]
        fields["posY"] = e["posY"]
        fields["posZ"] = e["posZ"]
        fields["textId1"] = e["textId1"]
        if "textDisableFlagId1" in e:
            fields["textDisableFlagId1"] = e["textDisableFlagId1"]
        if "textId2" in e:
            fields["textId2"] = e["textId2"]
        if "textDisableFlagId2" in e:
            fields["textDisableFlagId2"] = e["textDisableFlagId2"]
        if "textDisableFlagId3" in e:
            fields["textDisableFlagId3"] = e["textDisableFlagId3"]
        fields["selectMinZoomStep"] = e["selectMinZoomStep"]
        sinks[cat].add(e["id"], fields)
    for cat, sink in sinks.items():
        out_path = out_dir / f"{cat}.rows"
        sink.write(out_path)
        print(f"Written to {out_path}")

    # Summary
    from collections import Counter
    items = Counter()
    model_to_item = {e["model"]: e.get("primaryItem", "?") for e in aeg099 + aeg463}
    for n in onetime_nodes:
        if n["model"] in onetime_models:
            items[model_to_item.get(n["model"], n["model"])] += 1

    areas = Counter(e["areaNo"] for e in entries)
    print(f"\nBy area: {dict(sorted(areas.items()))}")
    print(f"Top items:")
    for item, cnt in items.most_common(10):
        print(f"  {item}: {cnt}")


if __name__ == "__main__":
    main()
