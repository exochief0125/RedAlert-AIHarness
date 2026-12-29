"""Per-turn MO hints. No game actions, memory mutation, hidden targets or file writes."""
from collections import defaultdict
from upgrade_slots import mo_rules


def enabled(row, flag):
    return row.get(flag, '') in ('yes', 'true', '1', 'on')


def items(row, key):
    return tuple(i.strip() for i in row.get(key, '').split(',') if i.strip() not in ('', 'none'))


def manual_carrier(row):
    """A transport in the rules, not live capacity. Scripted payloads are not free seats."""
    cap = row.get('passengers', '')
    return (cap.isdigit() and int(cap) > 0 and not enabled(row, 'nomanualenter')
            and not enabled(row, 'grinding') and not enabled(row, 'infantryabsorb')
            and not enabled(row, 'unitabsorb'))


def repair_ifv(row, rules):
    # IFVMode is zero-based, WeaponN one-based. Not every Gunner=yes has a mechanic.
    return (manual_carrier(row) and enabled(row, 'gunner')
            and row.get('weapon2') == 'repairbullet'
            and rules.get('repairbullet', {}).get('damage', '').startswith('-'))


def manual_power_issue(product, rules=None):
    """MO sidebar policy + limitations of this seat's single-cell order.

    VERA ext_modules/supers.rs exposes only granted entries, and Ready means
    granted+charged. A ChronoWarp post-click depends on the previous source,
    not its own charge. We cannot verify the pair from this mailbox.
    """
    if rules is None:
        rules = mo_rules()
    row = rules.get(product.lower(), {}) if isinstance(product,str) else {}
    if enabled(row,'sw.autofire') and row.get('sw.manualfire') in ('no','false','0','off'):
        return '规则自动触发，不可手动发射'
    if (row.get('type') in ('chronosphere','chronowarp') or enabled(row,'preclick')
            or enabled(row,'postclick') or row.get('sw.postdependent')):
        return '需要起点和终点，当前单点接口无法完成'
    return None


def commandable_powers(rows):
    """Preserve charging entries and scenario-defined powers, never mutate raw state."""
    return [p for p in rows if p.get('type') and not manual_power_issue(p['type'])]


def _spy_effect(row):
    if enabled(row, 'spyeffect.resetsuperweapons'):
        return '重置充能'
    if row.get('spyeffect.poweroutageduration', '0') != '0':
        return '断电'
    if enabled(row, 'spyeffect.custom'):
        return '渗透'
    power = row.get('power', '')
    return '断电' if power.isdigit() and int(power) else '渗透'


def capability_brief(packet):
    """Small lookup for the actual visible roster. All operations remain subject to live tools."""
    rules = mo_rules()
    own = defaultdict(list)
    for row in packet.get('我方', ()):
        if len(row) >= 13 and row[4] > 0 and row[1].lower() in rules:
            own[row[1]].append(row)
    result = {}
    if packet.get('受限支援'):
        result['不可点选'] = packet['受限支援']
    if not own:
        return result
    legal = packet.get('当前操作') or {}
    toggles = set(legal.get('可切换部署ID', ()))
    transforms = legal.get('非基地车变形ID按型号', {})
    pack = set(legal.get('可收起建筑ID', ()))
    actionable = {t for t, units in own.items() if any(u[0] in toggles for u in units)}
    def codes(kinds):
        return '/'.join(sorted(kinds)[:4])
    def add(kinds, text):
        if kinds and len(result) < 4:
            result[codes(kinds)] = text
    # Only templates and unit types here. The final reducer can omit distant
    # units, so no target IDs or commands based on those IDs enter these tips.
    enemy = {o['type'] for o in packet.get('已发现敌基地', ()) if o.get('target') is not None}
    enemy.update(row[1] for row in packet.get('可锁定敌方ID型号坐标血量', ()) if len(row) > 1)
    spies = {t for t in own if enabled(rules[t.lower()], 'infiltrate') and
             enabled(rules[t.lower()], 'agent') and not rules[t.lower()].get('fakeof')}
    if spies:
        choices = []
        for t in sorted(enemy):
            target = rules.get(t.lower(), {})
            if enabled(target, 'spyable'):
                choices.append(t + '可尝试' + _spy_effect(target))
        if choices:
            add(spies, '避开反间单位，capture可锁定敌建筑。' + '、'.join(choices[:3]))
    if enemy:
        add(own.keys() & {'GHOST', 'TANY'}, 'attack敌步兵或靠近薄弱建筑用副武器爆破。')
    add(own.keys() & transforms.keys() & {'DTRUCK', 'MAD'}, '部署会自爆，避开友军和建筑，交给专用行动。')
    restricted = {t for t in own if enabled(rules[t.lower()], 'nomanualenter')}
    add(restricted, '专用载荷，不当普通运兵车使用。')
    for t in sorted(own.keys() & transforms.keys()):
        if not any(u[0] in transforms[t] for u in own[t]):
            continue
        row = rules[t.lower()]
        if enabled(row, 'deploytofire') and row.get('deploysinto'):
            add([t], '先到安全阵地，停稳后deploy成' + row['deploysinto'].upper() + '发挥作用。')
        elif row.get('convert.deploy'):
            use = {'DEVO': '切换防空', 'DEVOD': '切回对地', 'ETNK': '切换标记模式',
                   'ETNK2': '切回主炮'}.get(t, '切换形态')
            add([t], 'deploy' + use + '→' + row['convert.deploy'].upper() + '，查新型号确认。')
    mobile = {t for t, rows in own.items() if any(u[0] in pack for u in rows)
              and enabled(rules.get(rules[t.lower()].get('undeploysinto'), {}), 'deploytofire')}
    add(mobile, '阵地转移时对可收起ID用undeploy。')
    if enemy:
        add(actionable & {'YURI', 'YURIPR'}, 'attack心控易受控敌军，步兵贴身时toggle_deploy释放心灵波。')
        add(actionable & {'DESO', 'DESOR'}, '远离友军、预判敌人路径后toggle_deploy辐射封路。')
    # Avoid describing a full carrier as an empty seat. Use observed count, not
    # InitialPayload, and never assume the actual occupant just from its type.
    empty = {t for t, units in own.items() if manual_carrier(rules[t.lower()])
             and any(u[12] == 1 and u[10] == 0 for u in units)}
    if any(enabled(rules[t.lower()], 'engineer') and rules[t.lower()].get('ifvmode') == '1' for t in own):
        add({t for t in empty if repair_ifv(rules[t.lower()], rules)},
            '空车可让闲置工程师enter提供维修，勿抢夺点人员。')
    if any(u[12] == 0 and not enabled(rules[t.lower()], 'engineer') for t in own for u in own[t]):
        add({t for t in empty if enabled(rules[t.lower()], 'opentopped')},
            '空车可让合格步兵enter随车射击。')
    if any(u[10] for u in own.get('GHTNK', ())):
        add(['GHTNK'], '自带铁骑兵，确认载员后在安全落点unload。')
    if any(u[4] < u[5] and u[12] == 0 for rows in own.values() for u in rows):
        add(own.keys() & {'AMEDIC'}, '随伤兵移动，在附近guard待自动救护。')
    if enemy:
        add(actionable & {'E1', 'GGI', 'SNIPE'}, '守要道时toggle_deploy增加射程，转移前收起。')
    return result
