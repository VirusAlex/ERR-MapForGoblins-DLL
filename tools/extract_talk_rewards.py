#!/usr/bin/env python3
"""Items handed out in NPC dialogue -> one marker source per NPC placement, with its show condition.

Nothing else in the pipeline reads talk scripts, so an item an NPC gives in conversation (Great-Jar's
Arsenal, the Forager Brood cookbooks, Sellen's and Boc's rewards ...) had no marker at all. This stage
finds them and says where and when each one is there to be had:

  1. talk_esd.py: every AwardItemLot in every talk script (t<TalkID>.esd), with the event-flag
     conditions on the way to it.
  2. MSB: every character part with a TalkID - that script's NPC, one entry per copy. An NPC who moves
     through a questline is several copies in several tiles, each enabled by its own flags.
  3. EMEVD of each copy's tile: when the copy is enabled (the path conditions to its
     ChangeCharacterEnableState(entity, Enabled), as a DNF over flags), its death flag (common event
     90005702) and its hostility flags (90005703). A copy enabled as a hostile is no source.
  4. The marker of a copy is shown while: some presence term holds AND the NPC is neither dead nor
     hostile AND no flag the dialogue requires OFF on every path to the grant is ON (a quest that
     failed or moved past the reward). Flags the dialogue requires ON are progress the player makes
     on the way (talk to him first, win the duels), so they do not hide the marker. Got-it is the
     lot's getItemFlagId and works like any loot's (textDisableFlagId1), else the flag the dialogue
     sets as it gives the item.

Skipped, with the reason in the summary: a lot nothing in MSB talks through, an empty or unknown lot, a
lot with no flag that says it was received (it could never hide), and a swap that takes an item and
records nothing (Jolan's ash upgrades: the player trades one version for the next).

Output: data/<profile>/talk_rewards.json - read by extract_all_items.py, which adds one record per
placement (source 'talk') so categories, labels, sub-lots and the supertile remap work as for any loot.
"""
import json
import os
import struct
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import config
import talk_esd
from talk_esd import SoulsFormats, Array, Object, SysType, String, SysFile, clr, _asm, _STATIC, _STR

OUT = config.DATA_DIR / 'talk_rewards.json'

_msb_read = _asm.GetType('SoulsFormats.MSBE').GetMethod('Read', _STATIC, None, _STR, None)
_emevd_read = _asm.GetType('SoulsFormats.EMEVD').GetMethod('Read', _STATIC, None, _STR, None)

HOSTILE_TEAM = 27
MAX_TERMS = 32
MAX_COND_TERMS = 16
# A talk script many characters share is not a person handing over a reward: ERR drives its online
# chest and Boss Rush rewards through scripts on hundreds of c1000 dummies (t000001300: 648 copies,
# t157600000: 89). No vanilla NPC has more than 9 copies (Boc).
MAX_COPIES = 16
DEAD_TEMPLATE = 90005702      # [Common] NPC death processing (entity, DEAD flag, ...)
HOSTILE_TEMPLATE = 90005703   # [Common] NPC hostile processing (entity, HOSTILE flag A, B, ...)


def source_roots():
    """Where the game reads files from, first match wins: the mod (or the overlay of an overlay
    profile; its merged dir stages only MSB/EMEVD/params), then the base game."""
    roots = []
    if config.PROFILE != 'vanilla':
        overlay = getattr(config, config.PROFILE.upper() + '_MOD_DIR', None)
        for r in (config.ERR_MOD_DIR, overlay):
            if r and Path(r).exists() and Path(r) not in roots:
                roots.append(Path(r))
    if config.GAME_DIR and Path(config.GAME_DIR).exists():
        roots.append(Path(config.GAME_DIR))
    return roots


def first_file(rel):
    for r in source_roots():
        p = r / rel
        if p.exists():
            return p
    return None


def union_files(rel_dir, pattern):
    """{file name: path} over all roots, the earlier root winning."""
    out = {}
    for r in reversed(source_roots()):
        d = r / rel_dir
        if d.is_dir():
            for p in d.glob(pattern):
                out[p.name.lower()] = p
    return out


# ---- talk scripts -----------------------------------------------------------------------------

def load_grants():
    scripts = {}
    for name, path in sorted(union_files('script/talk', '*.talkesdbnd.dcx').items()):
        for sname, esd in talk_esd.read_talk_archive(path).items():
            scripts.setdefault(sname, talk_esd.Script(sname, esd))
    grants = defaultdict(list)   # script -> [grant]
    for sname, s in scripts.items():
        for g in s.analyse():
            grants[sname].append(g)
    print(f'  {len(scripts)} talk scripts, {sum(len(v) for v in grants.values())} grant sites in {len(grants)}')
    return grants


# ---- params -----------------------------------------------------------------------------------

def load_item_lots():
    """ItemLotParam_map: lot -> (getItemFlagId, has items)."""
    from extract_all_items import read_param, param_to_dict, load_paramdefs  # noqa: the shared param reader
    reg = first_file('regulation.bin')
    bnd = SoulsFormats.SFUtil.DecryptERRegulation(str(reg))
    p = read_param(bnd, 'ItemLotParam_map', load_paramdefs())
    fields = {'getItemFlagId'} | {f'lotItemId0{i}' for i in range(1, 9)}
    rows = param_to_dict(p, fields)
    return {rid: (int(r.get('getItemFlagId', 0)), any(r.get(f'lotItemId0{i}', 0) for i in range(1, 9)))
            for rid, r in rows.items()}


# ---- MSB --------------------------------------------------------------------------------------

def _read_temp(reader, data, suffix):
    tmp = os.path.join(tempfile.gettempdir(), f'{os.getpid()}_mfg_tr{suffix}')
    SysFile.WriteAllBytes(tmp, data)
    try:
        return reader.Invoke(None, Array[Object]([tmp]))
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def load_talk_npcs(talk_ids):
    """Every MSB character whose TalkID has a grant: its copies."""
    out = defaultdict(list)
    files = union_files('map/MapStudio', '*.msb.dcx')
    for name, path in sorted(files.items()):
        msb = _read_temp(_msb_read, SoulsFormats.DCX.Decompress(str(path)).ToArray(), '.msb')
        for e in msb.Parts.Enemies:
            t = int(e.TalkID)
            if t <= 0 or t not in talk_ids:
                continue
            out[t].append({'map': name.split('.')[0], 'name': str(e.Name), 'entity': int(e.EntityID),
                           'npc': int(e.NPCParamID),
                           'x': float(e.Position.X), 'y': float(e.Position.Y), 'z': float(e.Position.Z)})
    print(f'  {sum(len(v) for v in out.values())} talking placements in {len(files)} MSBs')
    return out


# ---- EMEVD presence ---------------------------------------------------------------------------

_emevd_cache = {}


def load_emevd(map_name):
    if map_name in _emevd_cache:
        return _emevd_cache[map_name]
    p = first_file(f'event/{map_name}.emevd.dcx')
    ev = None
    if p:
        e = _read_temp(_emevd_read, SoulsFormats.DCX.Decompress(str(p)).ToArray(), '.emevd')
        ev = {}
        for x in e.Events:
            ins = [(int(i.Bank), int(i.ID), bytes(i.ArgData)) for i in x.Instructions]
            prm = [(int(q.InstructionIndex), int(q.TargetStartByte), int(q.SourceStartByte), int(q.ByteCount))
                   for q in (x.Parameters or [])]
            ev[int(x.ID)] = (ins, prm)
    _emevd_cache[map_name] = ev
    return ev


def _u32(b, o):
    return struct.unpack_from('<I', b, o)[0] if len(b) >= o + 4 else None


def _s8(b, o):
    return struct.unpack_from('<b', b, o)[0] if len(b) > o else None


def _instance(ins, prm, argbytes):
    out = [list(x) for x in ins]
    for ii, tgt, src, n in prm:
        if ii < len(out) and src + n <= len(argbytes):
            b = bytearray(out[ii][2])
            if tgt + n <= len(b):
                b[tgt:tgt + n] = argbytes[src:src + n]
                out[ii][2] = bytes(b)
    return [tuple(x) for x in out]


def _conj(term, lits):
    t = dict(term)
    for f, s in lits:
        if t.get(f, s) != s:
            return None
        t[f] = s
    return frozenset(t.items())


def path_conditions(ins):
    """DNF over (flag, state) for reaching each instruction of an event instance.

    Labels, GOTO/SKIP/END on a flag or on a condition group, IF/WAIT on a group (AND groups > 0, OR
    groups < 0) are modelled; an IF on a group of groups is not (its instruction is passed through
    unconstrained). A literal declared into a group is remembered until the group is used."""
    n = len(ins)
    labels = {}
    for i, (b, iid, a) in enumerate(ins):
        if b == 1014:
            labels.setdefault(iid, i)
    reach = defaultdict(set)
    reach[0].add(frozenset())
    groups = defaultdict(list)

    def add(j, terms):
        if j >= n:
            return
        cur = reach[j]
        for t in terms:
            if t is not None and t not in cur and len(cur) < MAX_TERMS:
                cur.add(t)

    def gtrue(R, lits, g):
        if not lits:
            return list(R)
        if g > 0:
            return [_conj(t, lits) for t in R]
        return [_conj(t, [lit]) for t in R for lit in lits]

    def gfalse(R, lits, g):
        if not lits:
            return list(R)
        neg = [(f, not s) for f, s in lits]
        if g < 0:
            return [_conj(t, neg) for t in R]
        return [_conj(t, [lit]) for t in R for lit in neg]

    for i in range(n):
        b, iid, a = ins[i]
        R = reach.get(i, set())
        if b == 3 and iid == 0 and len(a) >= 8:   # IF Event Flag (group, state, type, flag)
            g, st, f = _s8(a, 0), bool(a[1]), _u32(a, 4)
            if g == 0:
                if R:
                    add(i + 1, [_conj(t, [(f, st)]) for t in R])
            else:
                groups[g].append((f, st))
                if R:
                    add(i + 1, R)
            continue
        if not R:
            continue

        def grp(g):
            lits = groups.get(g, [])
            groups[g] = []
            return lits

        if b == 0 and iid == 0 and len(a) >= 3:          # IF Condition Group
            res, st, g = _s8(a, 0), bool(a[1]), _s8(a, 2)
            lits = grp(g)
            if res == 0:
                add(i + 1, gtrue(R, lits, g) if st else gfalse(R, lits, g))
            else:
                add(i + 1, R)
        elif b == 1000 and iid == 0 and len(a) >= 2:     # WAIT For Condition Group State
            st, g = bool(a[0]), _s8(a, 1)
            lits = grp(g)
            add(i + 1, gtrue(R, lits, g) if st else gfalse(R, lits, g))
        elif b == 1003 and iid == 101 and len(a) >= 8:   # GOTO IF Event Flag
            L, st, f = a[0], bool(a[1]), _u32(a, 4)
            j = labels.get(L)
            if j is not None:
                add(j, [_conj(t, [(f, st)]) for t in R])
            add(i + 1, [_conj(t, [(f, not st)]) for t in R])
        elif b == 1003 and iid == 1 and len(a) >= 8:     # SKIP IF Event Flag
            c, st, f = a[0], bool(a[1]), _u32(a, 4)
            add(i + 1 + c, [_conj(t, [(f, st)]) for t in R])
            add(i + 1, [_conj(t, [(f, not st)]) for t in R])
        elif b == 1003 and iid == 2 and len(a) >= 8:     # END IF Event Flag
            st, f = bool(a[1]), _u32(a, 4)
            add(i + 1, [_conj(t, [(f, not st)]) for t in R])
        elif b == 1000 and iid in (101, 107, 1, 7) and len(a) >= 3:  # GOTO / SKIP IF Condition Group
            tgt, st, g = a[0], bool(a[1]), _s8(a, 2)
            lits = grp(g)
            yes, no = gtrue(R, lits, g), gfalse(R, lits, g)
            taken, fall = (yes, no) if st else (no, yes)
            if iid in (101, 107):
                j = labels.get(tgt)
                if j is not None:
                    add(j, taken)
            else:
                add(i + 1 + tgt, taken)
            add(i + 1, fall)
        elif b == 1000 and iid in (2, 8) and len(a) >= 3:  # END IF Condition Group
            st, g = bool(a[1]), _s8(a, 2)
            lits = grp(g)
            add(i + 1, gfalse(R, lits, g) if st else gtrue(R, lits, g))
        elif b == 1000 and iid == 103:                   # GOTO Unconditionally
            j = labels.get(a[0])
            if j is not None:
                add(j, R)
        elif b == 1000 and iid == 3:                     # SKIP Unconditionally
            add(i + 1 + a[0], R)
        elif b == 1000 and iid == 4:                     # END Unconditionally
            pass
        elif (b == 1000 and iid == 105) or (b == 1003 and iid == 13):  # GOTO IF comparison / world type
            j = labels.get(a[0])
            if j is not None:
                add(j, R)
            add(i + 1, R)
        else:
            add(i + 1, R)
    return reach


def copy_tile(p):
    """The fine tile whose EMEVD runs a copy: the part-name prefix of a supertile placement, else its
    map; a LOD map (_01/_02) maps to its _00."""
    name, m = p['name'], p['map']
    tile = name.split('-')[0] if name.startswith('m') and '-' in name else m
    if tile.endswith(('_01', '_02')):
        tile = tile[:9] + '_00'
    return tile


_enable_index = None


def enable_index():
    """entity -> [(map, event id)] for every literal ChangeCharacterEnableState(entity, Enabled) in
    any EMEVD - for a copy whose own tile only ever disables it."""
    global _enable_index
    if _enable_index is None:
        _enable_index = defaultdict(list)
        for name in union_files('event', '*.emevd.dcx'):
            m = name.split('.')[0]
            ev = load_emevd(m)
            for eid, (ins, _prm) in (ev or {}).items():
                for b, iid, a in ins:
                    if b == 2004 and iid == 5 and len(a) >= 5 and a[4] == 1:
                        _enable_index[_u32(a, 0)].append((m, eid))
    return _enable_index


def presence(p):
    """{'kind', 'terms' (DNF, list of {flag: state}), 'dead', 'hostile'} for one copy."""
    ent = p['entity']
    tile = copy_tile(p)
    ev = load_emevd(tile)
    if ev is None and tile.endswith('_10'):
        ev = load_emevd(tile[:9] + '_00')
    rec = {'kind': None, 'terms': [], 'dead': [], 'hostile': []}
    if ev is None or not ent:
        rec['kind'] = 'always'      # nothing switches it: it simply stands there
        return rec
    eb = struct.pack('<I', ent)
    insts = []
    disabled = False

    def instances_in(events, own):
        cf = None
        for eid, (ins, prm) in events.items():
            for b, iid, a in ins:
                if b == 2000 and iid in (0, 6) and len(a) >= 8:
                    target, args = _u32(a, 4), a[8:]
                    pos = args.find(eb)
                    if pos < 0 or pos % 4:
                        continue
                    if iid == 6:
                        vals = [_u32(args, k) for k in range(0, len(args) - 3, 4)]
                        if own and target == DEAD_TEMPLATE and len(vals) >= 2:
                            rec['dead'].append(vals[1])
                        elif own and target == HOSTILE_TEMPLATE and len(vals) >= 3:
                            rec['hostile'] += [v for v in vals[1:3] if v]
                        else:
                            cf = cf if cf is not None else (load_emevd('common_func') or {})
                            if target in cf:
                                insts.append(_instance(*cf[target], args))
                    elif target in events:
                        insts.append(_instance(*events[target], args))
            if any(b == 2004 and iid == 5 and a[:4] == eb for b, iid, a in ins):
                insts.append(ins)

    instances_in(ev, True)
    terms, hostile_terms = [], []
    for ins in insts:
        en = [i for i, (b, iid, a) in enumerate(ins) if b == 2004 and iid == 5 and a[:4] == eb and len(a) > 4
              and a[4] == 1]
        if any(b == 2004 and iid == 5 and a[:4] == eb and len(a) > 4 and a[4] == 0 for b, iid, a in ins):
            disabled = True
        if not en:
            continue
        reach = path_conditions(ins)
        for i in en:
            hostile = False
            for b, iid, a in ins[i + 1:]:
                if b == 2004 and iid == 2 and a[:4] == eb and len(a) > 4 and a[4] == HOSTILE_TEAM:
                    hostile = True
                    break
                if b == 1014 or (b == 1000 and iid in (103, 4)):
                    break
            for t in reach.get(i, ()):
                (hostile_terms if hostile else terms).append(dict(t))
    if not terms and disabled:
        # Enabled from another tile's script (a questline that moves the NPC from afar).
        for m, eid in enable_index().get(ent, []):
            if m == tile:
                continue
            other = load_emevd(m) or {}
            insts.clear()
            instances_in({eid: other[eid]}, False)
            for ins in insts:
                reach = path_conditions(ins)
                for i, (b, iid, a) in enumerate(ins):
                    if b == 2004 and iid == 5 and a[:4] == eb and len(a) > 4 and a[4] == 1:
                        terms += [dict(t) for t in reach.get(i, ())]
    if terms:
        rec['kind'] = 'gated'
        rec['terms'] = terms
    elif not disabled:
        rec['kind'] = 'always'
    else:
        rec['kind'] = 'never'
    rec['hostile_terms'] = hostile_terms
    return rec


def simplify(terms):
    """Drop duplicates and terms implied by a shorter one (A or A&B = A)."""
    sets = sorted({frozenset(t.items()) for t in terms}, key=len)
    out = []
    for s in sets:
        if not any(o <= s for o in out):
            out.append(s)
    return [dict(s) for s in out]


# ---- assembly ---------------------------------------------------------------------------------

def main():
    print('=== Talk rewards ===')
    grants = load_grants()
    lots = load_item_lots()

    by_lot = defaultdict(lambda: {'scripts': set(), 'terms': [], 'sets': set(), 'takes': False})
    for sname, gl in grants.items():
        for g in gl:
            b = by_lot[(sname, g['lot'])]
            b['terms'] += g['terms']
            b['sets'] |= set(g['sets'])
            b['takes'] = b['takes'] or g['takes']

    talk_ids = {int(s[1:]) for s, _ in by_lot if s[1:].isdigit()}
    npcs = load_talk_npcs(talk_ids)

    # Presence of every copy first: the NPC's state flags (family = the 3-digit NPC id of tNNN......)
    # are the flags any of his copies' presence reads.
    pres_cache = {}
    family_state = defaultdict(set)
    family_co_on = defaultdict(set)   # pairs of state flags some copy needs ON together
    family_on = defaultdict(set)      # state flags some copy needs ON (where the NPC stands)

    def coherent(cond_term, fam):
        """False when the term needs two of the NPC's state flags ON that no copy ever needs ON
        together - two places at once (Boc at 3707 and 3708): that copy never gives it."""
        on = sorted(f for f, s in cond_term.items() if s and f in family_on[fam])
        return all((a, b) in family_co_on[fam] for i, a in enumerate(on) for b in on[i + 1:])
    for talk_id, copies in npcs.items():
        for p in copies:
            pk = (p['map'], p['name'], p['entity'])
            if pk not in pres_cache:
                pres_cache[pk] = presence(p)
            fam = f'{talk_id:09d}'[:3]
            for term in pres_cache[pk]['terms']:
                family_state[fam] |= set(term)
                on = sorted(f for f, s in term.items() if s)
                family_on[fam] |= set(on)
                for i, a in enumerate(on):
                    for b in on[i + 1:]:
                        family_co_on[fam].add((a, b))
    skipped = Counter()
    dropped = []   # every copy or lot left out, with why - talk_rewards_skipped.json
    skipped_lots = defaultdict(list)
    out = []
    for (sname, lot), g in sorted(by_lot.items()):
        flag_info = lots.get(lot)
        if flag_info is None or not flag_info[1]:
            skipped['empty or unknown lot'] += 1
            skipped_lots['empty or unknown lot'].append(lot)
            continue
        got = flag_info[0] or next(iter(sorted(g['sets'])), 0)
        if got <= 0:
            reason = 'item swap' if g['takes'] else 'no received flag'
            skipped[reason] += 1
            skipped_lots[reason].append(lot)
            continue
        if g['takes'] and not flag_info[0]:
            skipped['item swap'] += 1
            skipped_lots['item swap'].append(lot)
            continue
        copies = npcs.get(int(sname[1:]), [])
        if sname.startswith('t000') or len(copies) > MAX_COPIES:
            # NPC id 000: no character of its own (the dummy c1000 objects ERR talks through).
            skipped['system script (no NPC of its own)'] += 1
            skipped_lots['system script (no NPC of its own)'].append(lot)
            continue
        if not copies:
            skipped['no NPC in MSB'] += 1
            skipped_lots['no NPC in MSB'].append(lot)
            continue
        # The dialogue's own condition, as the copy's show condition. Every literal requiring a flag OFF
        # stays (the reward is gone once it is ON: the quest moved past it, failed, or it was given).
        # A literal requiring a flag ON stays only if it is one of the NPC's STATE flags - the flags
        # that place his copies (Boc: 3700-3709) - because then it says which copy gives the item
        # (Boc's Golden Seed: only the Roundtable Boc of flag 3707). Any other ON literal is progress
        # the player makes before the reward (win the duels, hand over the keepsake): the marker
        # shows from the start, as for any loot behind a door.
        state = family_state.get(sname[1:4], set())
        talk_terms = simplify([{f: s for f, s in tt.items() if f != got and (not s or f in state)}
                               for tt in g['terms']]) or [{}]
        blockers = sorted(set.intersection(*[{f for f, s in tt.items() if not s} for tt in talk_terms]))

        placements = []
        seen = set()
        for p in sorted(copies, key=lambda c: (c['map'].endswith('_10'), c['map'], c['name'])):
            key = (p['entity'] or p['name'], round(p['x'], 1), round(p['y'], 1), round(p['z'], 1))
            if key in seen:
                continue
            seen.add(key)
            pk = (p['map'], p['name'], p['entity'])
            if pk not in pres_cache:
                pres_cache[pk] = presence(p)
            pr = pres_cache[pk]
            if pr['kind'] == 'never':
                skipped['copy never enabled'] += 1
                dropped.append({'lot': lot, 'script': sname, 'map': p['map'], 'name': p['name'],
                                'why': 'copy never enabled'})
                continue
            hide = sorted(set(pr['dead']) | set(pr['hostile']))
            base_terms = pr['terms'] if pr['kind'] == 'gated' else [{}]
            cond = []
            for bt in base_terms:
                for tt in talk_terms:
                    c = _conj(frozenset(bt.items()), list(tt.items()) + [(f, False) for f in hide])
                    if c is not None and coherent(dict(c), sname[1:4]):
                        cond.append(dict(c))
            cond = simplify(cond)
            if not cond:
                # This copy never stands where the dialogue gives the item (Boc in Limgrave cannot give
                # the Golden Seed; his Roundtable copy does), or only while dead / hostile.
                skipped['copy cannot give it'] += 1
                dropped.append({'lot': lot, 'script': sname, 'map': p['map'], 'name': p['name'],
                                'why': 'copy cannot give it', 'terms': base_terms, 'talk': talk_terms,
                                'dead': pr['dead'], 'hostile': pr['hostile']})
                continue
            if len(cond) > MAX_COND_TERMS:
                cond = cond[:MAX_COND_TERMS]
                skipped['condition truncated (kept)'] += 1
            # A rule that is just the hide flags off and nothing else is the always-there case.
            placements.append({'map': p['map'], 'name': p['name'], 'entity': p['entity'], 'npc': p['npc'],
                               'x': round(p['x'], 3), 'y': round(p['y'], 3), 'z': round(p['z'], 3),
                               'presence': pr['kind'],
                               'cond': [[[f, bool(s)] for f, s in sorted(t.items())] for t in cond]})
        if not placements:
            skipped['no usable copy'] += 1
            skipped_lots['no usable copy'].append(lot)
            continue
        out.append({'lot': lot, 'script': sname, 'gotFlag': got, 'lotFlag': flag_info[0],
                    'blockers': blockers, 'placements': placements})

    # A lot handed out by several scripts (an NPC with two talk scripts) keeps one entry per copy.
    OUT.write_text(json.dumps(out, indent=1), encoding='utf-8')
    for k, v in skipped_lots.items():
        for lot in sorted(set(v)):
            dropped.append({'lot': lot, 'why': k})
    (config.DATA_DIR / 'talk_rewards_skipped.json').write_text(
        json.dumps(dropped, indent=1, default=lambda o: {str(k): v for k, v in o.items()}
                   if isinstance(o, dict) else str(o)), encoding='utf-8')
    n_pl = sum(len(r['placements']) for r in out)
    print(f'  {len(out)} rewards ({len({r["lot"] for r in out})} lots), {n_pl} NPC placements -> {OUT.name}')
    for k, v in skipped.most_common():
        print(f'  skipped: {k}: {v}' + (f'  lots {sorted(set(skipped_lots[k]))[:12]}' if skipped_lots[k] else ''))


if __name__ == '__main__':
    main()
