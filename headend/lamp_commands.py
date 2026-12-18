"""Resolve numbered lamp families for on/off, without broadening other controls."""
import re

from .ha_devices import MAX_COMPOUND_CLAUSES, has_negation, lamp_target, normalized, strip_wake_and_polite


def resolve_lamp_power(text, rows):
    if has_negation(text):
        return None
    words = normalized(strip_wake_and_polite(text))
    match = re.fullmatch(r'(?:turn|switch) (on|off) (.+)|(?:turn|switch) (.+) (on|off)', words)
    if not match:
        return None
    action, target = (match[1], match[2]) if match[1] else (match[4], match[3])
    named = lamp_target(target)
    if not named:
        return None
    family, number = named
    members = {}
    for row in rows:
        if not row['entity_id'].startswith('light.'):
            continue
        for name in row['spoken_names']:
            candidate = lamp_target(name)
            if candidate and candidate[0] == family and candidate[1] is not None:
                members.setdefault(candidate[1], {})[row['entity_id']] = row
    if not members:
        return None
    selected = members if number is None else {number: members.get(number, {})}
    if any(len(entries) > 1 for entries in selected.values()):
        return dict(kind='ambiguous')
    targets = {eid: row for index in sorted(selected) for eid, row in selected[index].items()}
    if number is None and len(targets) < 2:
        return dict(kind='unsupported', text='I could not find both numbered lamps. Name the lamp number to control one. No commands were sent.')
    if not targets:
        return dict(kind='unsupported', text='That numbered lamp is not in the inventory. No commands were sent.')
    if len(targets) > MAX_COMPOUND_CLAUSES:
        return dict(kind='unsupported', text=f'Please name up to {MAX_COMPOUND_CLAUSES} lamps at a time. No commands were sent.')
    if any(not all(row.get(key) for key in ('imported', 'enabled', 'present')) for row in targets.values()):
        return dict(kind='unsupported', text='A requested lamp is disabled or missing from the inventory. No commands were sent.')
    if any(row.get('state') in ('unknown', 'unavailable') for row in targets.values()):
        return dict(kind='unsupported', text='A requested lamp is unavailable in Home Assistant. No commands were sent.')
    return dict(kind='devices', matches=[(row, (action, None)) for row in targets.values()])
