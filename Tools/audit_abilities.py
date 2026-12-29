"""Read MO 3.3.6's local rule registries. No game window, model call or network.

Runtime/Python/python.exe -B -X utf8 Tools/audit_abilities.py --out report
Writes UTF-8 CSVs and an index. Omitting --out only prints the index.
"""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'AI'))

from capabilities import enabled, items, manual_carrier, manual_power_issue, repair_ifv
from upgrade_slots import mo_rules


BOOKS = {'infantrytypes':'步兵', 'vehicletypes':'车辆', 'aircrafttypes':'飞机', 'buildingtypes':'建筑'}
SIDES = ('盟军', '苏联', '厄普西隆', '焚风')
ROOTS = ('gacnst gapile allweap gayard gaairc', 'nacnst nahand sovweap nayard naair',
         'yacnst yabrck yurweap yayard yaairf', 'facnst fabarr foeweap fayard')
MISC = '其它及跨阵营'
REFERENCES = ('deploysinto', 'undeploysinto', 'convert.deploy', 'convert.water', 'convert.land',
              'powersupbuilding', 'freeunit', 'spawns', 'passengers.allowed', 'initialpayload.types')
SW = ('superweapon', 'superweapon2')
AUTOMATIC = {
    'factoryplant':'生产折扣', 'orepurifier':'采矿增益', 'cloning':'克隆',
    'powered':'依赖供电', 'overpowerable':'可增能', 'isgattling':'连续射击升档', 'sensors':'探测隐形',
    'detectdisguise':'反伪装', 'cloakable':'隐形', 'selfhealing':'自愈',
    'radar':'雷达', 'gapgenerator':'遮蔽', 'opentopped':'乘员开火', 'gunner':'乘员切换武器',
    'unitrepair':'维修设施', 'airportbound':'依赖机场',
    'isdesolator':'辐射部署', 'helipad':'机位', 'assaulter':'突击驻军', 'teleporter':'传送',
    'deploytofire':'展开后生效', 'ivan':'爆破', 'candisguise':'伪装', 'grinding':'回收消耗单位',
}
WEAPON_EFFECTS = {'mindcontrol':'心控', 'radiation':'辐射', 'parasite':'寄生',
                  'temporal':'时间武器', 'electricassault':'增能', 'ivanbomb':'放置炸药',
                  'psychicdamage':'心灵伤害', 'sonar':'声呐'}


def faction(row, rules):
    # Owner often lists all twelve countries on a *single* side's buildings.
    plan = row.get('aibaseplanningside')
    if plan in ('0','1','2','3'):
        return SIDES[int(plan)], 'AIBasePlanningSide'
    pre = set(items(row, 'prerequisite'))
    for name, group in zip(SIDES, ROOTS):
        if pre.intersection(group.split()):
            return name, 'Prerequisite'
    countries = set(items(row, 'owner'))
    must = items(row,'requiredhouses')
    if must:
        countries.intersection_update(must)
    countries.difference_update(items(row,'forbiddenhouses'))
    sides = rules.get('sides', {})
    found = [i for i,k in enumerate(('gdi','nod','thirdside','fourthside'))
             if countries.intersection(items(sides,k))]
    if len(found) == 1:
        return SIDES[found[0]], 'Owner/RequiredHouses/ForbiddenHouses'
    return MISC, '多方、地图或阵营不明'


def group(row):
    if 'ailock' in items(row,'prerequisite'):
        return '含AILOCK'
    if row.get('buildlimit') == '0':
        return 'BuildLimit=0'
    if not (row.get('techlevel','').isdigit() and int(row['techlevel']) <= 10):
        return '地图、变形或高等级'
    if not row.get('prerequisite'):
        return '无常规前提'
    if 'neutral' in items(row,'requiredhouses'):
        return '特殊国家'
    return '常规候选'


def title(code, row, labels):
    name = labels.get(code.upper(), (None,))[0] or row.get('name') or code.upper()
    return ' '.join(name.split())


def object_record(code, book, rules, labels, known, powers):
    row = rules[code]
    side, source = faction(row, rules)
    actions, risks, refs = [], [], []
    auto = [name for key,name in AUTOMATIC.items() if enabled(row, key)]
    if row.get('airstriketeam'):
        auto.append('空袭')
    if row.get('spawns'):
        auto.append('子单位')
    places = []
    for key in REFERENCES:
        for t in items(row, key):
            places.append(key+'='+t.upper())
            if t not in known:
                refs.append(key+'='+t)
    if enabled(row,'engineer'):
        actions.append('capture 工程')
    if enabled(row,'occupier'):
        actions.append('capture 步兵进楼')
    if enabled(row,'infiltrate'):
        actions.append('capture 渗透')
    if enabled(row,'c4'):
        actions.append('plant_c4')
    if enabled(row,'vehiclethief'):
        risks.append('劫车无专用工具，需验证通用指令')
    if enabled(row,'harvester'):
        actions.append('harvest')
    if enabled(row,'bunker'):
        actions.append('enter 合格车进堡')
        risks.append('读实际驻车关系，非载员数')
    if enabled(row,'canbeoccupied'):
        actions.append('capture 可驻楼')
    if enabled(row,'capturable'):
        actions.append('capture 可争夺')
    if enabled(row,'spyable'):
        actions.append('capture 可渗透')
    if enabled(row,'grinding'):
        risks.append('进入将消耗单位')
    elif enabled(row,'infantryabsorb'):
        actions.append('enter 吸收步兵')
    if row.get('passengers','0') != '0' and book in ('vehicletypes','aircrafttypes'):
        if manual_carrier(row):
            actions.append('enter 搭载')
            if not enabled(row,'nomanualunload'):
                actions.append('unload 卸载')
            if repair_ifv(row,rules):
                auto.append('工程师维修炮')
        if enabled(row,'nomanualenter'):
            risks.append('禁止手动装载')
        if enabled(row,'nomanualunload'):
            risks.append('禁止手动卸载')
        if row.get('initialpayload.types'):
            risks.append('自带乘员，先查剩余空间')
    if row.get('factory'):
        actions.append('queue '+row['factory'])
    if row.get('powersupbuilding'):
        actions.append('place 安装升级')
    if items(row,'deploysinto') or any(enabled(row,k) for k in ('deployer','issimpledeployer','deployfire')):
        actions.append('toggle_deploy' if book == 'infantrytypes' else 'deploy')
        risks.append('需当轮可部署ID')
    if row.get('undeploysinto'):
        actions.append('undeploy 需确认可收起')
    if enabled(row,'nomanualfire'):
        risks.append('禁止手动开火')
    if row.get('fakeof') or code in ('yappxt','yatxch','yacxst') or row.get('name','').startswith('fake '):
        risks.append('伪装或诱饵')
    defer = ''
    if book=='buildingtypes':
        if code in ('yappxt','yatxch','yacxst') or row.get('name','').startswith('fake '):
            defer='假建筑'
        elif enabled(row,'wall') or row.get('armor')=='gate':
            defer='门墙需连续布局'
    weapons = [v for k,v in row.items() if v not in ('none','') and
               (k in ('primary','secondary','occupyweapon') or
                k.startswith('weapon') and k[6:].isdigit())]
    for wid in dict.fromkeys(weapons):
        if wid not in rules:
            refs.append('weapon='+wid)
        weapon = rules.get(wid,{})
        wh = rules.get(weapon.get('warhead'),{})
        if weapon.get('damage','').startswith('-'):
            auto.append('治疗或维修武器')
        if enabled(weapon,'suicide'):
            risks.append('自爆武器')
        if wid in ('sealc4','tanyac4'):
            actions.append('attack 近身爆破')
        auto.extend(name for key,name in WEAPON_EFFECTS.items() if enabled(wh,key))
    linked = [t for key in SW for t in items(row,key)]
    for t in linked:
        if t not in powers:
            refs.append('superweapon='+t)
    if any(not manual_power_issue(t,rules) for t in linked):
        actions.append('superweapon 查本局就绪表')
    risks.extend(issue for t in linked if (issue:=manual_power_issue(t,rules)))
    def join(values):
        return '、'.join(dict.fromkeys(values))
    return dict(型号=code.upper(),名称=title(code,row,labels),分类=BOOKS[book],阵营=side,归属依据=source,
                来源=group(row),策略暂缓=defer,科技等级=row.get('techlevel',''),造价=row.get('cost',''),
                前提=row.get('prerequisite',''),国家=row.get('owner',''),限定国家=row.get('requiredhouses',''),
                排除国家=row.get('forbiddenhouses',''),护甲=row.get('armor',''),
                武器及搭载武器=join(w.upper() for w in weapons),支援能力=join(t.upper() for t in linked),
                容量=row.get('passengers',''),单体体积上限=row.get('sizelimit',''),
                可驻人数=row.get('maxnumberoccupants',''),车内武器槽=row.get('opentransportweapon',''),
                步战车模式=row.get('ifvmode',''),关联=join(places),
                条件接口=join(actions),规则特性=join(auto),限制及待验=join(risks),缺失引用=join(refs))


def inventory(rules, labels):
    if not all(rules.get(k) for k in (*BOOKS,'superweapontypes')):
        raise ValueError('MO 类型表缺失，检查本地 Client/expandmo99.mix')
    known = {t for key in BOOKS for t in rules[key].values()}
    powers = set(rules['superweapontypes'].values())
    missing = (known | powers) - rules.keys()
    if missing:
        raise ValueError('缺少规则段 '+str(sorted(missing)))
    rows, sources = [], defaultdict(list)
    for book in BOOKS:
        for t in dict.fromkeys(rules[book].values()):
            row = object_record(t,book,rules,labels,known,powers)
            rows.append(row)
            for key in SW:
                for name in items(rules[t],key):
                    sources[name].append(t.upper())
    extras = []
    for t in sorted(powers):
        data = rules[t]
        kind = data.get('type','')
        status = manual_power_issue(t,rules) or '仅本局就绪并可选择时尝试superweapon'
        extras.append(dict(代号=t.upper(),名称=title(t,data,labels),效果类型=kind,条件接口=status,
                           来源型号='、'.join(sources[t]),后续能力=data.get('sw.postdependent',''),
                           规则目标=data.get('sw.aitargeting',''),充能=data.get('rechargetime','')))
    return rows, extras


def summary(rows, extras):
    regular = [r for r in rows if r['来源']=='常规候选']
    return dict(型号数=len(rows),分类=dict(Counter(r['分类'] for r in rows)),支援与超武数=len(extras),
                支援限制分布=dict(Counter(r['条件接口'] for r in extras)),
                常规候选数=len(regular),常规策略暂缓=dict(Counter(r['策略暂缓'] for r in regular if r['策略暂缓'])),
                常规候选分类={k:dict(Counter(r['分类'] for r in regular if r['阵营']==k))
                              for k in (*SIDES,MISC)},
                常规候选无中文名=[r['型号'] for r in regular if not any('一'<=c<='鿿' for c in r['名称'])],
                缺失引用={r['型号']:r['缺失引用'] for r in rows if r['缺失引用']},
                说明='常规候选按基础规则筛选，本局可造表优先。条件接口仅表示对应工具路径，空列表示未识别专用操作。实际权限、执行结果、地图特例须由引擎确认。')


def write_report(directory, rows, extras):
    directory.mkdir(parents=True,exist_ok=True)
    for filename, data in (('units.csv',rows),('powers.csv',extras)):
        with (directory/filename).open('w',encoding='utf-8-sig',newline='') as file:
            writer = csv.DictWriter(file, fieldnames=list(data[0]))
            writer.writeheader()
            for row in data:
                writer.writerow({k:"'"+v if v.startswith(('=', '+', '-', '@')) and
                                 not v.lstrip('-').isdigit() else v for k,v in row.items()})
    (directory/'summary.json').write_text(json.dumps(summary(rows,extras),ensure_ascii=False,indent=2),
                                          encoding='utf-8')


def main():
    from production import labels
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path)
    args = parser.parse_args()
    rows, extras = inventory(mo_rules(),labels())
    report = summary(rows,extras)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if args.out:
        write_report(args.out,rows,extras)
    return int(bool(report['缺失引用']))


if __name__ == '__main__':
    raise SystemExit(main())
