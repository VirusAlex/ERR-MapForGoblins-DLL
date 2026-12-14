#!/usr/bin/env python3
"""Extract goods category tables from EquipParamGoods (regulation.bin).

Outputs (into config.DATA_DIR, profile-aware):
  - goods_sort_groups.json       {goods_id: sortGroupId} for goodsType==0 rows
  - goods_crafting_ids.json      [ids] goodsType==2, plus recipe-consumed goods of type 14 (crafting materials)
  - goods_sorcery_ids.json       [ids] goodsType in (5, 17)   (sorceries)
  - goods_incantation_ids.json   [ids] goodsType in (16, 18)  (incantations)
  - goods_spirit_ash_ids.json    [ids] goodsType in (7, 8)  (spirit ash summons - BOTH types;
                                 vanilla/overhauls keep enemy-type ashes like "Giant Rat Ashes"
                                 at goodsType 7, which were previously missed. ERR renumbers ashes
                                 into 300000-399999 and matches them by range instead, unaffected.)
  - goods_steed_regalia_ids.json [ids] the Spectral Steed Regalia goods block (Torrent's
                                 caparisons, patch 1.17) - see the note at the collection
  - goods_keyitem_ids.json       [ids] goodsType in (1, 12)  (key items + info/notes;
                                 the "Quest - Progression" catch-all set. goodsType 1 = key item
                                 (medallions, needles, tools, letters, rings, prosthetics, eyes...),
                                 12 = info/note/cross-message. The catch-all skips items already
                                 claimed by a more-specific category (first-match-wins) and the
                                 'Map:' fragments handled by the World - Maps generator.)

Consumed by generate_loot.py category filters. Rules were derived by
matching the previously-committed tables against EquipParamGoods: ash/craft
matched their goodsType sets exactly; sorcery/incantation/sort_groups matched
on goodsType with only since-added rows differing (the old tables were a
snapshot of an earlier data version - this extractor keeps them fresh).
"""
import sys
import io
import os
import json
import tempfile
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

import config
from pythonnet import load as _pyload
_pyload('coreclr')
from System.Reflection import Assembly
from System import Array, Type as SysType, Object
from System.IO import File as SysFile

asm = Assembly.LoadFrom(str(config.SOULSFORMATS_DLL))
import SoulsFormats

_str = SysType.GetType('System.String')
_pr = asm.GetType('SoulsFormats.PARAM').BaseType.GetMethod('Read', Array[SysType]([_str]))


def main():
    src = config.require_err_mod_dir()
    out = config.DATA_DIR
    out.mkdir(parents=True, exist_ok=True)

    defs = {}
    for xml in config.PARAMDEF_DIR.glob('*.xml'):
        try:
            d = SoulsFormats.PARAMDEF.XmlDeserialize(str(xml), False)
            if d and d.ParamType:
                defs[str(d.ParamType)] = d
        except Exception:
            pass

    bnd = SoulsFormats.SFUtil.DecryptERRegulation(str(src / 'regulation.bin'))
    goods = None
    for f in bnd.Files:
        if 'EquipParamGoods' in str(f.Name):
            tmp = os.path.join(tempfile.gettempdir(), str(os.getpid()) + '_goods.param')
            SysFile.WriteAllBytes(tmp, f.Bytes.ToArray())
            goods = _pr.Invoke(None, Array[Object]([tmp]))
            goods.ApplyParamdef(defs[str(goods.ParamType)])
            break
    if goods is None:
        sys.exit('EquipParamGoods not found in regulation')

    # Torrent's caparisons (Tarnished Pack, game patch 1.17) are key items (goodsType 1), so the
    # Quest - Progression catch-all used to swallow them. The patch gave them their own goods-id
    # block, which is what their category keys on: 2009600/610/620 in every build measured
    # (vanilla, ERR, Convergence), with the block's only other row - 2009500 - a different
    # goodsType. sortGroupId does NOT work: ERR files them under a group of their own (66), but in
    # vanilla they sit in group 60 with 153 unrelated items.
    STEED_REGALIA_IDS = range(2009600, 2009700)
    STEED_REGALIA_GOODS_TYPE = 1
    sort_groups = {}
    steed_regalia_ids = []
    by_type = {1: [], 2: [], 3: [], 5: [], 7: [], 8: [], 10: [], 12: [], 16: [], 17: [], 18: []}
    for r in goods.Rows:
        rid = int(r.ID)
        gtype = sortg = None
        for c in r.Cells:
            nm = str(c.Def.InternalName)
            if nm == 'goodsType':
                gtype = int(c.Value)
            elif nm == 'sortGroupId':
                sortg = int(c.Value)
        if gtype == 0:
            sort_groups[rid] = sortg if sortg is not None else 255
        if rid in STEED_REGALIA_IDS and gtype == STEED_REGALIA_GOODS_TYPE:
            steed_regalia_ids.append(rid)
        if gtype in by_type:
            by_type[gtype].append(rid)

    # Ammo ids from EquipParamWeapon.wepType (81=Arrow, 83=Great Arrow, 85=Bolt,
    # 86=Ballista Bolt). Lets the Ammo-vs-Armaments split be by weapon class instead
    # of a brittle id range: overhaul/SOTE weapons (Smithscript Dagger/Cirque/Rosary,
    # Backhand Blade, Great Katana... wepType 88-95) sit at high ids that an id range
    # would mistake for ammo. NB wepType 87 = Torch, a weapon, so it is NOT ammo.
    AMMO_WEPTYPES = {81, 83, 85, 86}
    ammo_ids = []
    for f in bnd.Files:
        if 'EquipParamWeapon' in str(f.Name):
            tmpw = os.path.join(tempfile.gettempdir(), str(os.getpid()) + '_weapon.param')
            SysFile.WriteAllBytes(tmpw, f.Bytes.ToArray())
            wp = _pr.Invoke(None, Array[Object]([tmpw]))
            wp.ApplyParamdef(defs[str(wp.ParamType)])
            for r in wp.Rows:
                for c in r.Cells:
                    if str(c.Def.InternalName) == 'wepType':
                        if int(c.Value) in AMMO_WEPTYPES:
                            ammo_ids.append(int(r.ID))
                        break
            break

    # Crafting materials are also what the crafting kit CONSUMES: the goods that the recipes
    # (ShopLineupParam_Recipe.mtrlId -> EquipMtrlSetParam materialId01-06, materialCate 4 = goods)
    # use up, when they carry the reinforcement-material type (14). Elden Ring Reborn (2026-12)
    # moved 110 gathering materials to goodsType 14 while its recipes still consume 67 of them
    # (Smoldering Butterfly in 13 recipes, as in the base game), and the crafting category lost
    # ~475 markers. The base game has no such row: its type-14 goods are upgrade stones, which no
    # recipe uses. goodsType-0 recipe inputs (Ruin Fragment, Roundrock) keep their own categories.
    def param_rows(name):
        for f in bnd.Files:
            if os.path.basename(str(f.Name).replace(chr(92), '/')) == name + '.param':
                tmpp = os.path.join(tempfile.gettempdir(), f'{os.getpid()}_{name}.param')
                SysFile.WriteAllBytes(tmpp, f.Bytes.ToArray())
                p = _pr.Invoke(None, Array[Object]([tmpp]))
                p.ApplyParamdef(defs[str(p.ParamType)])
                return {int(r.ID): {str(c.Def.InternalName): c.Value for c in r.Cells} for r in p.Rows}
        return {}

    goods_type = {}
    for r in goods.Rows:
        for c in r.Cells:
            if str(c.Def.InternalName) == 'goodsType':
                goods_type[int(r.ID)] = int(c.Value)
                break
    mtrl_sets = param_rows('EquipMtrlSetParam')
    consumed = set()
    for rec in param_rows('ShopLineupParam_Recipe').values():
        ms = mtrl_sets.get(int(rec.get('mtrlId', -1)), {})
        for k in range(1, 7):
            mid, cate = int(ms.get(f'materialId0{k}', -1)), int(ms.get(f'materialCate0{k}', -1))
            if mid > 0 and cate == 4:
                consumed.add(mid)
    recipe_materials = sorted(i for i in consumed if goods_type.get(i) == 14)
    print(f'  recipe-consumed goods of the reinforcement-material type (14): {len(recipe_materials)}')

    def dump(name, obj):
        with open(out / name, 'w', encoding='utf-8') as f:
            json.dump(obj, f)
        print(f'  {name}: {len(obj)}')

    dump('goods_sort_groups.json', {str(k): v for k, v in sorted(sort_groups.items())})
    dump('goods_crafting_ids.json', sorted(set(by_type[2]) | set(recipe_materials)))
    dump('goods_sorcery_ids.json', sorted(by_type[5] + by_type[17]))
    dump('goods_incantation_ids.json', sorted(by_type[16] + by_type[18]))
    dump('goods_spirit_ash_ids.json', sorted(by_type[7] + by_type[8]))
    dump('goods_keyitem_ids.json', sorted(by_type[1] + by_type[3] + by_type[12]))
    dump('goods_crystal_tear_ids.json', sorted(by_type[10]))
    dump('goods_steed_regalia_ids.json', sorted(set(steed_regalia_ids)))
    dump('weapon_ammo_ids.json', sorted(set(ammo_ids)))


if __name__ == '__main__':
    main()
