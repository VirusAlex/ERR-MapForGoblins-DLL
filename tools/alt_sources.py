"""A one-of item with a second source: hide the marker once the player has the item from the other one.

The rule is checked against the profile's own regulation on every build: it applies only while both lots
still award the same item, and the hide flag is read from the other lot (getItemFlagId), never written down
here. A data change that splits the two sources makes the rule step aside with a warning, so the marker
falls back to its own pickup flag alone.

Why not a general rule. "maxNum 1 and two sources" also catches consumables whose second copy is worth
having (Blessing of Marika; ERR's Raw Meat Dumpling), and the needle's second source has no marker of its
own (it is awarded by an event), so a rule over marked sources would not even see it. What makes the second
copy pointless here is the quest, which the data does not say.
"""
import config

# lot whose marker hides -> the other lot awarding the same item
ALT_SOURCES = {
    # Miquella's Needle (goods 2190, maxNum 1): the shiny item in Malenia's arena (m15_00, lot 15000990,
    # flag 15007990) and the one the flower gives for the Unalloyed Gold Needle at the end of Millicent's
    # quest (m15_00 event 15000713 -> lot 103240, flag 400324). Same in vanilla and ERR. Nexus report
    # 2026-10-20: "can be picked up but still appears on the map".
    15000990: 103240,
}

_lots = None
_warned = set()


def _lot_table():
    global _lots
    if _lots is None:
        from extract_all_items import read_param, load_paramdefs
        import SoulsFormats
        bnd = SoulsFormats.SFUtil.DecryptERRegulation(str(config.require_err_mod_dir() / 'regulation.bin'))
        pd = load_paramdefs()
        _lots = {}
        for row in read_param(bnd, 'ItemLotParam_map', pd).Rows:
            v = {str(c.Def.InternalName): str(c.Value) for c in row.Cells}
            _lots[int(row.ID)] = (int(v.get('lotItemCategory01', 0)), int(v.get('lotItemId01', 0)),
                                  int(v.get('getItemFlagId', 0)))
    return _lots


def alt_source_flag(lot_id):
    """The other source's pickup flag for this lot's marker, or 0."""
    other = ALT_SOURCES.get(int(lot_id or 0))
    if not other:
        return 0
    lots = _lot_table()
    mine, theirs = lots.get(int(lot_id)), lots.get(other)
    if not mine or not theirs or mine[:2] != theirs[:2] or not theirs[2]:
        if lot_id not in _warned:
            _warned.add(lot_id)
            print(f'  [alt-source] WARNING: lot {lot_id} and lot {other} no longer award the same item '
                  f'({mine} vs {theirs}) - rule skipped')
        return 0
    return theirs[2]
