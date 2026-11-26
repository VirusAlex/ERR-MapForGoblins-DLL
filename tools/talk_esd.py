#!/usr/bin/env python3
"""Talk ESD (script/talk/*.talkesdbnd.dcx) reading for the dialogue-reward markers.

What a talk script hands out, and under which event flags. Read straight from the ESD bytes: the state
machines come from SoulsFormats' ESD class, the expressions (conditions, command arguments) are EzState
bytecode decoded here. No external decompiler: esdtool cannot write out two of ERR's archives (m00_00,
m60_00) and is not something the pipeline may run.

EzState bytecode (ESDLang EzSemble/EzInfixor.cs is the reference): a stack machine.
  00-7F push (b - 64)          80 push f32           81 push f64          82 push i32
  84-8A call with 0-6 args: the args are on top, the function id below them
  8C +  8D neg  8E -  8F *  90 /  91 <=  92 >=  93 <  94 >  95 ==  96 !=  98 &&  99 ||  9A !
  A5 push UTF-16 string        A6 'continue if false' marker (no value)
  A7-AE SetREG0-7 (1 arg)      AF-B6 GetREG0-7       B7 'abort if false' marker (no value)
  B8 state-machine argument (index on the stack)     B9 the called machine's result
  BA 'call still running'      A1 end
State machines: a command in bank 6 calls machine <id> with its arguments; inside it, B8 reads them.
Bank 7 id -1 returns. Talk commands used here: bank 1 id 104 AwardItemLot(lot), id 11 SetEventFlag(flag,
state), id 52 PlayerEquipmentQuantityChange(category, item, change). Talk function 15 = GetEventFlag(flag).

The analysis: every (machine, argument values) instance reachable from the script's root machines is
walked as a graph of states. Each state carries the conditions met on the way to it as a small DNF over
(event flag, wanted state) literals - a condition taken means it held and every condition listed before
it in the same state did not. Only flag literals are kept (a test on anything else - a menu choice, an
item count - constrains nothing here); a negated conjunction keeps nothing either. The DNF is capped, so
a state reached in more ways than MAX_TERMS keeps the first ones: the result is the conditions of the
paths found, not a proof over all of them.
"""
import os
import struct
import tempfile
from collections import defaultdict
from pathlib import Path

import config

from pythonnet import load as _load_runtime
_load_runtime("coreclr")
import clr  # noqa: E402
clr.AddReference(str(config.SOULSFORMATS_DLL))
import SoulsFormats  # noqa: E402
from System import Array, Object, Type as SysType, String  # noqa: E402
from System.IO import File as SysFile  # noqa: E402
from System.Reflection import Assembly, BindingFlags  # noqa: E402

_asm = Assembly.LoadFrom(str(config.SOULSFORMATS_DLL))
_STATIC = BindingFlags.Public | BindingFlags.Static | BindingFlags.FlattenHierarchy
_STR = Array[SysType]([clr.GetClrType(String)])
_esd_read = _asm.GetType('SoulsFormats.ESD').GetMethod('Read', _STATIC, None, _STR, None)
_bnd4_read = _asm.GetType('SoulsFormats.BND4').GetMethod('Read', _STATIC, None, _STR, None)

AWARD_ITEM_LOT = (1, 104)
SET_EVENT_FLAG = (1, 11)
EQUIP_QUANTITY_CHANGE = (1, 52)
CALL_MACHINE_BANK = 6
FN_GET_EVENT_FLAG = 15
MAX_TERMS = 32
MAX_INSTANCES = 4000

_BIN = {0x8C: '+', 0x8E: '-', 0x8F: '*', 0x90: '/', 0x91: '<=', 0x92: '>=', 0x93: '<', 0x94: '>',
        0x95: '==', 0x96: '!=', 0x98: '&&', 0x99: '||'}
_UN = {0x8D: 'neg', 0x9A: '!'}


def _read_via_temp(reader, data, suffix):
    tmp = os.path.join(tempfile.gettempdir(), f'{os.getpid()}_mfg_talk{suffix}')
    SysFile.WriteAllBytes(tmp, data)
    try:
        return reader.Invoke(None, Array[Object]([tmp]))
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def read_talk_archive(path):
    """{script name (t...): ESD} for one .talkesdbnd.dcx."""
    data = SoulsFormats.DCX.Decompress(str(path)).ToArray()
    bnd = _read_via_temp(_bnd4_read, data, '.bnd')
    out = {}
    for f in bnd.Files:
        name = Path(str(f.Name).replace('\\', '/')).stem
        if not name.startswith('t'):
            continue
        out[name] = _read_via_temp(_esd_read, f.Bytes.ToArray() if hasattr(f.Bytes, 'ToArray') else f.Bytes,
                                   '.esd')
    return out


# ---- expressions ------------------------------------------------------------------------------

def decode(code):
    """EzState bytecode -> expression tuple, or ('?',) when it does not reduce to one value.
    ('k', v) constant, ('f', id, args) function call, ('b', op, l, r), ('u', op, x), ('arg', i),
    ('res',) machine result, ('run',) call-running sentinel, ('reg', i)."""
    b = bytes(code)
    st = []
    i = 0
    try:
        while i < len(b):
            c = b[i]
            if c <= 0x7F:
                st.append(('k', c - 64))
            elif c == 0x80:
                st.append(('k', struct.unpack_from('<f', b, i + 1)[0]))
                i += 4
            elif c == 0x81:
                st.append(('k', struct.unpack_from('<d', b, i + 1)[0]))
                i += 8
            elif c == 0x82:
                st.append(('k', struct.unpack_from('<i', b, i + 1)[0]))
                i += 4
            elif 0x84 <= c <= 0x8A:
                n = c - 0x84
                args = st[len(st) - n:] if n else []
                del st[len(st) - n:]
                fid = st.pop()
                st.append(('f', fid[1] if fid[0] == 'k' else None, args))
            elif c in _BIN:
                r = st.pop()
                left = st.pop()
                st.append(('b', _BIN[c], left, r))
            elif c in _UN:
                st.append(('u', _UN[c], st.pop()))
            elif c == 0xA5:
                j = i + 1
                while j + 1 < len(b) and (b[j] or b[j + 1]):
                    j += 2
                st.append(('k', b[i + 1:j].decode('utf-16-le', 'replace')))
                i = j + 1
            elif c in (0xA6, 0xB7, 0xA1):
                pass
            elif 0xA7 <= c <= 0xAE:
                st.append(('setreg', c - 0xA7, st.pop()))
            elif 0xAF <= c <= 0xB6:
                st.append(('reg', c - 0xAF))
            elif c == 0xB8:
                idx = st.pop()
                st.append(('arg', idx[1] if idx[0] == 'k' else None))
            elif c == 0xB9:
                st.append(('res',))
            elif c == 0xBA:
                st.append(('run',))
            else:
                return ('?',)
            i += 1
    except (IndexError, struct.error):
        return ('?',)
    # A trailing value below the result is how some scripts encode a register write before the test.
    return st[-1] if st else ('?',)


def evaluate(e, env):
    """A constant value of an expression under machine-argument bindings, else None."""
    k = e[0]
    if k == 'k':
        return e[1]
    if k == 'arg':
        return env[e[1]] if e[1] is not None and e[1] < len(env) else None
    if k == 'u' and e[1] == 'neg':
        v = evaluate(e[2], env)
        return -v if isinstance(v, (int, float)) else None
    if k == 'b' and e[1] in '+-*':
        a, c = evaluate(e[2], env), evaluate(e[3], env)
        if isinstance(a, (int, float)) and isinstance(c, (int, float)):
            return {'+': a + c, '-': a - c, '*': a * c}[e[1]]
    return None


def _flag_lit(e, env):
    """GetEventFlag(f) -> (f, True)."""
    if e[0] == 'f' and e[1] == FN_GET_EVENT_FLAG and len(e[2]) == 1:
        f = evaluate(e[2][0], env)
        if isinstance(f, int) and f > 0:
            return (f, True)
    return None


def literals(e, env):
    """A test as a conjunction [(flag, state)], or None if it is not one."""
    k = e[0]
    if k == 'b' and e[1] == '&&':
        a, c = literals(e[2], env), literals(e[3], env)
        return a + c if a is not None and c is not None else None
    if k == 'u' and e[1] == '!':
        inner = literals(e[2], env)
        if inner is not None and len(inner) == 1:
            return [(inner[0][0], not inner[0][1])]
        return None
    if k == 'b' and e[1] in ('==', '!='):
        lit = _flag_lit(e[2], env)
        c = evaluate(e[3], env)
        if lit is None:
            lit, c = _flag_lit(e[3], env), evaluate(e[2], env)
        if lit is not None and c in (0, 1):
            want = (c == 1) == (e[1] == '==')
            return [(lit[0], want)]
        return None
    lit = _flag_lit(e, env)
    return [lit] if lit else None


def _conj(term, lits):
    t = dict(term)
    for f, s in lits:
        if t.get(f, s) != s:
            return None
        t[f] = s
    return frozenset(t.items())


# ---- machines ---------------------------------------------------------------------------------

class Script:
    """One talk ESD: its machines and what reaching each AwardItemLot requires."""

    def __init__(self, name, esd):
        self.name = name
        self.machines = {}
        for gid in esd.StateGroups.Keys:
            states = {}
            for sid in esd.StateGroups[gid].Keys:
                states[int(sid)] = esd.StateGroups[gid][sid]
            self.machines[int(gid) & 0xFFFFFFFF] = states
        self._cmd_cache = {}

    def roots(self):
        """The machines nothing calls: the script's entry points (t..._1, _1000, _2000 ...)."""
        called = set()
        for states in self.machines.values():
            for st in states.values():
                for cmd in list(st.EntryCommands) + list(st.WhileCommands) + list(st.ExitCommands):
                    if int(cmd.CommandBank) == CALL_MACHINE_BANK:
                        called.add(int(cmd.CommandID) & 0xFFFFFFFF)
        return sorted(m for m in self.machines if m not in called)

    def _cmds(self, cmds):
        out = []
        for c in cmds:
            out.append(((int(c.CommandBank), int(c.CommandID)), [decode(a) for a in c.Arguments]))
        return out

    def state_cmds(self, machine, sid):
        key = (machine, sid)
        if key not in self._cmd_cache:
            st = self.machines[machine][sid]
            self._cmd_cache[key] = (self._cmds(st.EntryCommands) + self._cmds(st.WhileCommands)
                                    + self._cmds(st.ExitCommands))
        return self._cmd_cache[key]

    def transitions(self, machine, sid):
        """[(test expressions that must hold, prior tests that must fail, target or None, pass cmds)]."""
        out = []

        def walk(conds, held, failed):
            prior = []
            for c in conds:
                ev = decode(c.Evaluator)
                cmds = self._cmds(c.PassCommands)
                tgt = int(c.TargetState) if c.TargetState is not None else None
                if c.Subconditions is not None and c.Subconditions.Count:
                    walk(c.Subconditions, held + [ev], failed + prior)
                    if tgt is not None or cmds:
                        out.append((held + [ev], failed + prior, tgt, cmds))
                else:
                    out.append((held + [ev], failed + prior, tgt, cmds))
                prior = prior + [ev]
        walk(self.machines[machine][sid].Conditions, [], [])
        return out

    def analyse(self):
        """[{lot, terms (DNF), sets (flags set ON in the granting state/edge), takes (item taken there)}]."""
        reach = defaultdict(set)          # (instance, state) -> DNF terms
        instances = {}                    # (machine, env tuple) -> entry state
        work = []

        def entry_of(machine):
            states = self.machines.get(machine)
            if not states:
                return None
            return 0 if 0 in states else min(states)

        def seed(machine, env, terms):
            if machine not in self.machines:
                return
            inst = (machine, env)
            if inst not in instances:
                if len(instances) >= MAX_INSTANCES:
                    return
                instances[inst] = entry_of(machine)
            add(inst, instances[inst], terms)

        def add(inst, sid, terms):
            cur = reach[(inst, sid)]
            grew = False
            for t in terms:
                if t is not None and t not in cur and len(cur) < MAX_TERMS:
                    cur.add(t)
                    grew = True
            if grew:
                work.append((inst, sid))

        for r in self.roots():
            seed(r, (), {frozenset()})

        grants = []
        seen_grants = set()

        def scan_cmds(cmds, env, terms, where):
            sets = []
            takes = False
            for (bank_id, args) in cmds:
                if bank_id == SET_EVENT_FLAG and len(args) >= 2:
                    f, s = evaluate(args[0], env), evaluate(args[1], env)
                    if isinstance(f, int) and s:
                        sets.append(f)
                elif bank_id == EQUIP_QUANTITY_CHANGE and len(args) >= 3:
                    q = evaluate(args[2], env)
                    if isinstance(q, (int, float)) and q < 0:
                        takes = True
            for (bank_id, args) in cmds:
                if bank_id == AWARD_ITEM_LOT and args:
                    lot = evaluate(args[0], env)
                    if not isinstance(lot, int) or lot <= 0:
                        continue
                    key = (lot, where, tuple(sorted(map(tuple, map(sorted, terms)))))
                    if key in seen_grants:
                        continue
                    seen_grants.add(key)
                    grants.append({'lot': lot, 'terms': [dict(t) for t in terms], 'sets': sets,
                                   'takes': takes, 'where': where})

        while work:
            inst, sid = work.pop()
            machine, env = inst
            terms = reach[(inst, sid)]
            if sid not in self.machines[machine]:
                continue
            cmds = self.state_cmds(machine, sid)
            scan_cmds(cmds, env, terms, (machine, sid))
            for (bank_id, args) in cmds:
                if bank_id[0] == CALL_MACHINE_BANK:
                    sub = bank_id[1] & 0xFFFFFFFF
                    seed(sub, tuple(evaluate(a, env) for a in args), terms)
            for held, failed, tgt, pcmds in self.transitions(machine, sid):
                lits = []
                ok = True
                for ev in held:
                    lv = literals(ev, env)
                    if lv:
                        lits += lv
                for ev in failed:
                    lv = literals(ev, env)
                    if lv is not None and len(lv) == 1:
                        lits.append((lv[0][0], not lv[0][1]))
                new = {_conj(t, lits) for t in terms} - {None}
                if not new or not ok:
                    continue
                if pcmds:
                    scan_cmds(pcmds, env, new, (machine, sid, tgt))
                    for (bank_id, args) in pcmds:
                        if bank_id[0] == CALL_MACHINE_BANK:
                            seed(bank_id[1] & 0xFFFFFFFF, tuple(evaluate(a, env) for a in args), new)
                if tgt is not None and tgt in self.machines[machine]:
                    add(inst, tgt, new)
        return grants


def load_scripts(talk_dir):
    """{script name: Script} for every talk archive in a script/talk dir."""
    out = {}
    for p in sorted(Path(talk_dir).glob('*.talkesdbnd.dcx')):
        for name, esd in read_talk_archive(p).items():
            out[name] = Script(name, esd)
    return out
