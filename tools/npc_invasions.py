"""NPC sessions - the game's pseudo-multiplayer fights - read off the profile's own MSB and EMEVD.

Two kinds, one mechanism: the player invades an NPC's world through a red sign (Volcano Manor's
targets, Varre, Millicent, Leda's band...), or is summoned through a gold sign to help an NPC against
others (Sellen against Jerren, Millicent against her sisters, Hornsent / Ansbach against Leda). The
map offers the sign while the fight is open. Everything the marker needs is in the data, linked by
values the events share - nothing is listed here:

  1. The END event: a running event instance that ends a session (IssueEndofPseudoMultiplayer-
     Notification, 2003:74). The flags it sets ON are the COMPLETION flags (Leda: 20012146 -> 7625;
     the 90005796 / 90005797 / 90005798 / 90005799 templates -> 7601-7624).
  2. The SIGN event: a running event instance that offers the sign - an action button on an asset
     (3:24) - and ends for good once a completion flag is ON. Its asset is the marker's spot, its
     "IfEventFlag ON" conditions say when the sign is offered (the marker shows only then), its other
     End-if-ON flags are further ways the fight goes away.

Who the fight is against: the named characters (or members of a character group: Millicent's sisters,
15005706) the end event waits on - the invaded host, the enemies a summon is called to beat. When it waits
on none of them (a nameless c1000 "dummy" host), those of the running event that sets the flag the end
event waits on (Leda's band: 20010775 sets 4929 on the death of 20010720-24, whose first is Needle Knight
Leda). MSB PseudoMultiplayer / OnlinePseudoMultiplayer events only say which host a session has.

"Running" = some InitializeEvent / InitializeCommonEvent starts it (or a constructor, 0 / 50), with its
parameters substituted from that call. Checked in game 2026-12-09 (vanilla 1.17.1, Deck): the m20_01
sign shows "Respond to the call of Needle Knight Leda and her allies" once 20019257 is ON, "Yes" starts
the session, and the host's death sets 7625.
"""
import struct
from collections import defaultdict

import config
from collapsing_floors import _read

_cache = None


def _u32(a, o):
    return struct.unpack_from('<I', a, o)[0] if o + 4 <= len(a) else 0


def _files(sub, pattern):
    """Files as the game loads them: the profile's own copy, else the base game's."""
    files = {p.name: p for p in (config.GAME_DIR / sub).glob(pattern)}
    files.update({p.name: p for p in (config.require_err_mod_dir() / sub).glob(pattern)})
    return [files[n] for n in sorted(files)]


def _running_instances():
    """[(event id, [(bank, id, arg bytes)])] for every running event instance, parameters substituted."""
    events, calls = {}, []
    for path in _files('event', '*.emevd.dcx'):
        try:
            em = _read('emevd', path)
        except Exception:
            continue
        for ev in em.Events:
            events.setdefault(int(ev.ID), ev)
            for ins in ev.Instructions:
                a = bytes(ins.ArgData)
                if int(ins.Bank) == 2000 and int(ins.ID) in (0, 6) and len(a) >= 8:
                    calls.append((_u32(a, 4), a[8:]))
    out = []
    for eid in (0, 50):
        if eid in events:
            out.append((eid, [(int(i.Bank), int(i.ID), bytes(i.ArgData)) for i in events[eid].Instructions]))
    for target, args in calls:
        ev = events.get(target)
        if ev is None or target in (0, 50):
            continue
        inst = [(int(i.Bank), int(i.ID), bytearray(bytes(i.ArgData))) for i in ev.Instructions]
        for p in ev.Parameters:
            k, t, src, n = int(p.InstructionIndex), int(p.TargetStartByte), int(p.SourceStartByte), int(p.ByteCount)
            if k < len(inst) and src + n <= len(args) and t + n <= len(inst[k][2]):
                inst[k][2][t:t + n] = args[src:src + n]
        out.append((target, [(b, i, bytes(a)) for b, i, a in inst]))
    return out


def _flags_on(inst):
    return {_u32(a, 4) for b, i, a in inst if b == 2003 and i in (66, 69) and len(a) >= 9 and a[8] == 1}


def _waited_chars(inst):
    return {_u32(a, 4) for b, i, a in inst if b == 4 and len(a) >= 8 and _u32(a, 4) > 0}


def _refers_to(inst, entity):
    return any((b == 4 and _u32(a, 4) == entity) or (b == 2004 and _u32(a, 0) == entity) for b, i, a in inst)


def find(npc_name_id):
    """[{map, tile, x, y, z, host, show_flag, done_flags, completion, fighters, name_id, name_entity}].

    npc_name_id(npc_param_id) -> NpcName id (0 = none). Cached per process."""
    global _cache
    if _cache is not None:
        return _cache
    fights, assets, enemies, members = [], {}, {}, defaultdict(list)
    for path in _files('map/MapStudio', '*.msb.dcx'):
        map_name = path.name.replace('.msb.dcx', '')
        try:
            msb = _read('msb', path)
        except Exception:
            continue
        for coll in ('PseudoMultiplayers', 'OnlinePseudoMultiplayers'):
            for e in getattr(msb.Events, coll):
                if int(e.HostEntityID) > 0:
                    fights.append((map_name, str(e.Name), int(e.HostEntityID)))
        for a in msb.Parts.Assets:
            if int(a.EntityID) > 0 and not int(getattr(a, 'GameEditionDisable', 0) or 0):
                assets.setdefault(int(a.EntityID), (map_name, float(a.Position.X), float(a.Position.Y), float(a.Position.Z)))
        for e in msb.Parts.Enemies:
            if int(e.EntityID) > 0:
                enemies.setdefault(int(e.EntityID), (map_name, int(e.NPCParamID)))
            for g in e.EntityGroupIDs:
                if int(g) > 0:
                    members[int(g)].append((int(e.EntityID), int(e.NPCParamID)))
    if not fights:
        _cache = []
        return _cache

    running = _running_instances()
    setters = defaultdict(list)
    for eid, inst in running:
        for f in _flags_on(inst):
            setters[f].append(inst)

    def named(refs):
        """[(entity, npc param)] of the named characters behind entity ids and character group ids."""
        out = set()
        for r in refs:
            for ent, npc in ([(r, enemies[r][1])] if r in enemies else members.get(r, ())):
                if npc_name_id(npc) > 0:
                    out.add((ent, npc))
        return sorted(out)

    # Sessions: an END instance (ends a pseudo-multiplayer session, 2003:74) and a SIGN instance (an action
    # button on an asset, 3:24) that share a completion flag - the end sets it, the sign ends for good on it.
    ends_by_flag = defaultdict(list)
    for eid, inst in running:
        if any(b == 2003 and i == 74 for b, i, a in inst):
            for f in _flags_on(inst):
                ends_by_flag[f].append(inst)
    out, seen = [], set()
    for eid, inst in running:
        if not any(b == 3 and i == 24 for b, i, a in inst):
            continue
        end_on = {_u32(a, 4) for b, i, a in inst if b == 1003 and i == 2 and len(a) >= 8 and a[0] == 0 and a[1] == 1}
        completion = sorted(f for f in end_on if f in ends_by_flag)
        if not completion:
            continue
        sign = next(_u32(a, 8) for b, i, a in inst if b == 3 and i == 24 and len(a) >= 12)
        if (sign, completion[0]) in seen:
            continue
        seen.add((sign, completion[0]))
        spot = assets.get(sign)
        if spot is None:
            continue
        ends = [e for f in completion for e in ends_by_flag[f]]
        show = [_u32(a, 4) for b, i, a in inst if b == 3 and i == 0 and len(a) >= 8 and a[1] == 1 and 0 < a[0] < 128]
        # Who the fight is against: the named characters the end event waits on - the invaded host, the
        # enemies a summon is called to beat; when it waits on none of them, those of the running events
        # that set the flag it waits on (Leda's band: 4929). Not both: a flag the end event checks can
        # as well be a way to FAIL (m21_00's 21002729 is set on the death of the player's ally Leda).
        chars = named(set().union(*(_waited_chars(e) for e in ends)))
        if not chars:
            refs = set()
            for e in ends:
                for f in {_u32(a, 4) for b, i, a in e if b == 3 and i == 0 and len(a) >= 8 and a[1] == 1}:
                    for st in setters.get(f, ()):
                        refs |= _waited_chars(st)
            chars = named(refs)
        if not chars:
            continue
        name_entity, name_npc = chars[0]
        sign_map = spot[0]
        parts = sign_map.split('_')
        hosts = [h for m, nm, h in fights if any(_refers_to(e, h) for e in ends)]
        out.append({
            'map': sign_map, 'tile': (int(parts[0][1:]), int(parts[1]), int(parts[2])),
            'x': spot[1], 'y': spot[2], 'z': spot[3],
            'host': hosts[0] if hosts else 0, 'event': eid, 'sign': sign,
            'show_flag': show[0] if show else 0, 'show_flags': show,
            'completion': completion, 'done_flags': sorted(end_on - set(completion)),
            'fighters': sorted({e for e, n in chars if e > 0}), 'name_entity': name_entity,
            'name_id': npc_name_id(name_npc),
        })
    _cache = out
    return out
