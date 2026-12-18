"""Bounded Home Assistant controls, sensor reads, and exact-name speech matching.

The browser receives controls, never arbitrary service-call authority. Each action
is rebuilt from the entity's current attributes before a request is sent to HA.
"""
import math
import re
from functools import lru_cache

ENTITY_PATTERN = r'[a-z_]+\.[a-z0-9_]+'

CURATED_SENSOR_CLASSES = {
    'temperature', 'humidity', 'aqi', 'pm25', 'pm10',
    'carbon_dioxide', 'carbon_monoxide', 'volatile_organic_compounds',
    'power', 'energy',
}
CURATED_BINARY_CLASSES = {
    'door', 'garage_door', 'window', 'opening', 'lock',
    'moisture', 'problem', 'smoke', 'gas', 'motion', 'occupancy',
}
DIAGNOSTIC_SUFFIXES = (
    '_led', '_auto_update_enabled', '_auto_off_enabled', '_emergency_heat',
    '_one_touch_locking', '_rssi', '_signal_strength', '_uptime', '_ip', '_diagnostic',
)
SPOKEN_UNITS = {
    '°f': 'degrees Fahrenheit',
    'f': 'degrees Fahrenheit',
    '°c': 'degrees Celsius',
    'c': 'degrees Celsius',
    '%': 'percent',
    'w': 'watts',
    'kw': 'kilowatts',
    'kwh': 'kilowatt hours',
    'wh': 'watt hours',
    'ppm': 'parts per million',
    'ppb': 'parts per billion',
    'µg/m³': 'micrograms per cubic meter',
    'ug/m3': 'micrograms per cubic meter',
}
BINARY_CLASS_STATES = {
    'door': ('open', 'closed'),
    'garage_door': ('open', 'closed'),
    'window': ('open', 'closed'),
    'opening': ('open', 'closed'),
    'lock': ('unlocked', 'locked'),
    'moisture': ('wet', 'dry'),
    'motion': ('detected', 'clear'),
    'occupancy': ('occupied', 'clear'),
    'problem': ('problem detected', 'clear'),
    'smoke': ('smoke detected', 'clear'),
    'gas': ('gas detected', 'clear'),
}


def normalized(text):
    words = re.sub(r'[^\w]+', ' ', text.casefold()).strip()
    return re.sub(r'\bbackyard\b', 'back yard', words)


def attributes_for_inventory(attributes):
    keys = ('supported_features', 'supported_color_modes', 'brightness', 'color_temp_kelvin',
            'min_color_temp_kelvin', 'max_color_temp_kelvin', 'percentage', 'current_position',
            'temperature', 'current_temperature', 'target_temp_low', 'target_temp_high',
            'min_temp', 'max_temp', 'target_temp_step', 'hvac_modes', 'options', 'min', 'max',
            'step', 'unit_of_measurement', 'volume_level', 'device_class', 'code_format')
    result = {}
    for key in keys:
        value = attributes.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            result[key] = value
        elif isinstance(value, str):
            result[key] = value[:150]
        elif isinstance(value, list):
            result[key] = [v[:100] for v in value[:100] if isinstance(v, str)]
    return result


def controls(entity_id, attrs):
    domain = entity_id.split('.')[0]
    a = attributes_for_inventory(attrs)
    features = int(a.get('supported_features', 0))
    result = []

    def add(key, label, service, field=None, **extra):
        result.append(dict(key=key, label=label, service=service, field=field, **extra))

    def power(on=True, off=True):
        if on: add('on', 'Turn on', 'turn_on', expected='on')
        if off: add('off', 'Turn off', 'turn_off', expected='off')

    if domain in ('light', 'switch', 'input_boolean'):
        power()
    elif domain == 'fan':
        power(bool(features & 32), bool(features & 16))
        if features & 1: add('speed', 'Speed %', 'set_percentage', 'percentage', kind='number', min=0, max=100, step=1)
    elif domain == 'cover':
        for bit, key, label, state in [(1, 'open', 'Open', 'open'), (2, 'close', 'Close', 'closed'), (8, 'stop', 'Stop', None)]:
            if features & bit: add(key, label, key+'_cover', expected=state)
        if features & 4: add('position', 'Open %', 'set_cover_position', 'position', kind='number', min=0, max=100, step=1)
    elif domain == 'lock':
        # PIN-based locks need a separate credential flow; do not collect codes here.
        if not a.get('code_format'):
            add('lock', 'Lock', 'lock', expected='locked')
            add('unlock', 'Unlock', 'unlock', expected='unlocked')
    elif domain == 'climate':
        if features & 3:
            add('temperature', 'Target temperature', 'set_temperature', 'temperature', kind='number',
                min=a.get('min_temp', 7), max=a.get('max_temp', 35), step=a.get('target_temp_step', .5))
            for key, label in [('heating_temperature', 'Heating target'), ('cooling_temperature', 'Cooling target')]:
                add(key, label, 'set_temperature', 'temperature', kind='number',
                    min=a.get('min_temp', 7), max=a.get('max_temp', 35), step=a.get('target_temp_step', .5))
        if features & 2:
            add('temperature_range', 'Low / high temperature', 'set_temperature', kind='range',
                min=a.get('min_temp', 7), max=a.get('max_temp', 35), step=a.get('target_temp_step', .5))
        if a.get('hvac_modes'):
            add('mode', 'Mode', 'set_hvac_mode', 'hvac_mode', kind='select', options=a['hvac_modes'])
    elif domain == 'media_player':
        power(bool(features & 128), bool(features & 256))
        for bit, key, service in [(16384, 'play', 'media_play'), (1, 'pause', 'media_pause'), (4096, 'stop', 'media_stop')]:
            if features & bit: add(key, key.title(), service)
        if features & 4: add('volume', 'Volume %', 'volume_set', 'volume_level', kind='number', min=0, max=100, step=1)
    elif domain in ('scene', 'script'):
        add('activate', 'Activate' if domain == 'scene' else 'Run', 'turn_on')
    elif domain in ('button', 'input_button'):
        add('press', 'Press', 'press')
    elif domain in ('select', 'input_select') and a.get('options'):
        add('option', 'Option', 'select_option', 'option', kind='select', options=a['options'])
    elif domain in ('number', 'input_number') and 'min' in a and 'max' in a:
        add('value', 'Value', 'set_value', 'value', kind='number', min=a['min'], max=a['max'], step=a.get('step', 1))
    if domain == 'light':
        modes = set(a.get('supported_color_modes', []))
        if modes & {'brightness', 'color_temp', 'white', 'hs', 'xy', 'rgb', 'rgbw', 'rgbww'}:
            add('brightness', 'Brightness %', 'turn_on', 'brightness_pct', kind='number', min=0, max=100, step=1)
        if 'color_temp' in modes and 'min_color_temp_kelvin' in a and 'max_color_temp_kelvin' in a:
            add('color_temperature', 'Color temperature (K)', 'turn_on', 'color_temp_kelvin', kind='number',
                min=a['min_color_temp_kelvin'], max=a['max_color_temp_kelvin'], step=1)
        if modes & {'hs', 'xy', 'rgb', 'rgbw', 'rgbww'}:
            add('color', 'Color', 'turn_on', 'rgb_color', kind='color')
    return result


def capabilities(entity_id, attrs):
    keys = [c['key'] for c in controls(entity_id, attrs)]
    if not keys and entity_id.split('.')[0] in ('sensor', 'binary_sensor'):
        return ['read']
    result = ['on_off'] if 'on' in keys and 'off' in keys else []
    result += [k for k in keys if k not in ('on', 'off') or 'on_off' not in result]
    # Report color-temperature capability even if this integration omits its bounds.
    if entity_id.startswith('light.') and 'color_temp' in attrs.get('supported_color_modes', []) and 'color_temperature' not in result:
        result.append('color_temperature')
    order = ['on_off', 'brightness', 'color_temperature', 'color']
    return sorted(result, key=lambda k: order.index(k) if k in order else len(order))


def default_import(entity_id, attrs):
    # Configuration and diagnostic entities remain visible for deliberate import.
    domain = entity_id.split('.')[0]
    setting = entity_id.endswith(DIAGNOSTIC_SUFFIXES)
    if setting:
        return False
    if domain == 'sensor':
        return attrs.get('device_class') in CURATED_SENSOR_CLASSES
    if domain == 'binary_sensor':
        return attrs.get('device_class') in CURATED_BINARY_CLASSES
    return bool(controls(entity_id, attrs)) and domain in (
        'light', 'switch', 'fan', 'cover', 'climate', 'lock', 'media_player', 'scene', 'script', 'input_boolean'
    )


def format_entity_state(entity_id: str, name: str, current: str, attrs: dict) -> str:
    domain = entity_id.split('.')[0]
    dev_class = str(attrs.get('device_class', '')).casefold()
    if domain == 'binary_sensor' and dev_class in BINARY_CLASS_STATES and current in ('on', 'off'):
        on_word, off_word = BINARY_CLASS_STATES[dev_class]
        return f'{name} is {on_word if current == "on" else off_word}.'
    if domain == 'sensor':
        unit = str(attrs.get('unit_of_measurement', '')).strip()
        spoken_unit = SPOKEN_UNITS.get(unit.casefold(), unit)
        value_txt = current
        try:
            num = float(current)
            if math.isfinite(num):
                rounded = round(num, 1)
                value_txt = str(int(rounded)) if rounded == int(rounded) else str(rounded)
        except ValueError:
            pass
        suffix = f' {spoken_unit}' if spoken_unit else ''
        return f'{name} is {value_txt}{suffix}.'
    detail = f'{name} is {current}.'
    if 'current_temperature' in attrs:
        detail += f" Current temperature is {attrs['current_temperature']}."
    return detail


def status_words(text: str) -> str:
    """Normalize polite/current-status phrasing without discarding action clauses."""
    words = normalized(text)
    words = re.sub(r'^(?:(?:hey|okay|ok) )?(?:adam|jarvis)\b *', '', words)
    words = re.sub(r'^(?:please )?(?:can|could|would) (?:you|we) (?:please )?', '', words)
    words = re.sub(r'^(?:please )?(?:tell me|show me|let me know) ', '', words)
    words = re.sub(r'^please ', '', words)
    words = re.sub(r'^now ', '', words)
    words = re.sub(r'\bwhat s\b', 'what is', words)
    words = re.sub(r'\b(?:currently|right now|at the moment)\b', '', words)
    words = re.sub(r' please$', '', words)
    return ' '.join(words.split())


def summary_intent(text: str) -> str | None:
    """Match read-only multi-entity status questions (doors/windows, locks, lights, leaks)."""
    if not isinstance(text, str) or len(text) > 300:
        return None
    lower = status_words(text)
    if re.search(r'\b(?:do not|don t|dont|never|turn|switch|set|dim)\b', lower):
        return None
    if re.fullmatch(
        r'(?:are any|which|what|how many) (?:of the )?(?:doors?|windows?|doors? or windows?|doors? and windows?) (?:are )?(?:open|closed|ajar)|'
        r'are all (?:of )?(?:the )?(?:doors?|windows?|doors? and windows?|doors? or windows?) (?:closed|shut)|'
        r'check (?:all )?(?:the )?(?:doors?|windows?|doors? and windows?)',
        lower,
    ):
        if 'window' in lower and 'door' not in lower:
            return 'windows'
        if 'door' in lower and 'window' not in lower:
            return 'doors'
        return 'openings'
    if re.fullmatch(
        r'(?:are all|are the) (?:of )?(?:the )?(?:doors?|locks?) locked|'
        r'(?:are any|which|what) (?:of the )?(?:doors?|locks?) (?:are )?unlocked|'
        r'check (?:all )?(?:the )?locks?',
        lower,
    ):
        return 'locks'
    if re.fullmatch(
        r'(?:are any|which|what|how many) (?:(?:of )?the )?lights? (?:are )?on|'
        r'are all (?:of )?(?:the )?lights? off|'
        r'(?:did|have) (?:i|we) (?:leave|left) (?:any |any of the |the )?lights? on|'
        r'check (?:all )?(?:the )?lights?',
        lower,
    ):
        return 'lights'
    if re.fullmatch(
        r'(?:are there any|any|check for) (?:water )?leaks?',
        lower,
    ):
        return 'leaks'
    return None


def _supports_metric(metric: str, target_raw: str, entity_id: str, attrs: dict) -> bool:
    if metric in target_raw:
        return True
    domain = entity_id.split('.')[0] if entity_id else ''
    dev_class = str((attrs or {}).get('device_class', '')).casefold()
    if metric == 'temperature':
        return domain == 'climate' or dev_class == 'temperature' or 'current_temperature' in (attrs or {}) or str((attrs or {}).get('unit_of_measurement', '')).casefold() in ('°f', '°c', 'f', 'c')
    if metric == 'humidity':
        return dev_class == 'humidity'
    if metric in ('air quality', 'co2', 'carbon dioxide'):
        return dev_class in ('aqi', 'pm25', 'pm10', 'carbon_dioxide', 'carbon_monoxide', 'volatile_organic_compounds')
    if metric in ('power', 'energy'):
        return dev_class in ('power', 'energy')
    if metric == 'battery':
        return dev_class == 'battery'
    return True


MAX_COMPOUND_CLAUSES = 4

_PLURAL_SUFFIXES = {
    'light': 'lights?',
    'lights': 'lights?',
    'switch': 'switch(?:es)?',
    'switches': 'switch(?:es)?',
    'lamp': 'lamps?',
    'lamps': 'lamps?',
    'fan': 'fans?',
    'fans': 'fans?',
    'door': 'doors?',
    'doors': 'doors?',
    'lock': 'locks?',
    'locks': 'locks?',
    'window': 'windows?',
    'windows': 'windows?',
    'blind': 'blinds?',
    'blinds': 'blinds?',
    'shade': 'shades?',
    'shades': 'shades?',
}
_SHARED_NOUNS = set(_PLURAL_SUFFIXES)

_HA_CLAUSE_STARTER = (
    r'(?:(?:please\s+)?(?:(?:can|could|would)\s+(?:you|we)\s+)?(?:please\s+)?)'
    r'(?:'
    r'(?:turn|switch)\s+(?:on\b|off\b|the\b|[a-z0-9])|'
    r'(?:open|close|shut|stop|lock|unlock|play|pause|activate|run|press|set|dim)\s+(?:the\b|[a-z0-9])|'
    r'(?:is|are)\s+(?:any\b|all\b|the\b|there\b|[a-z0-9])|'
    r'(?:what\s+is|what\s*\'?s|whats|which|how\s+(?:many|warm|hot|cold|cool|chilly|humid)|check|read)\b'
    r')'
)


def has_negation(text: str) -> bool:
    if not isinstance(text, str):
        return False
    lower = normalized(text)
    return bool(
        re.search(r'\b(?:do not|don t|dont|never)\b', lower)
        or re.search(r'\b(?:can|could|would) (?:you|we) (?:please )?not\b', lower)
        or re.search(r'(?:\A|\band )not\b', lower)
    )


def strip_wake_and_polite(text: str) -> str:
    cleaned = re.sub(r'^\s*(?:hey|okay|ok)[ ,]+(?:jarvis|adam)\b[\s,.!?]*', '', text or '', flags=re.I)
    cleaned = re.sub(r'^\s*(?:please[ ,]+)?(?:can|could|would)\s+(?:you|we)[ ,]+(?:please[ ,]+)?', '', cleaned, flags=re.I)
    cleaned = cleaned.strip().rstrip('.!?').strip()
    cleaned = re.sub(r'\bbackyard\b', 'back yard', cleaned, flags=re.I)
    return re.sub(r'^please\s+|\s+please$', '', cleaned, flags=re.I).strip()


def is_ha_control_clause(text: str) -> bool:
    cleaned = strip_wake_and_polite(text)
    return bool(
        re.match(
            r'^(?:turn|switch|open|close|shut|stop|lock|unlock|play|pause|activate|run|press|set|dim)\b',
            cleaned,
            flags=re.I,
        )
    )


def split_explicit_steps(text: str) -> list[tuple[str, int]]:
    """Retain explicit 'then' stage boundaries while splitting command clauses."""
    cleaned = strip_wake_and_polite(text)
    if not cleaned:
        return []
    parts = re.split(
        r'(,\s*and\s+then\s+|,\s*then\s+|\s+and\s+then\s+|\s+then\s+|,\s*and\s+also\s+|\s+and\s+also\s+|,\s*also\s+|,\s*and\s+|\s+and\s+|,\s+)(?='
        + _HA_CLAUSE_STARTER
        + r')',
        cleaned,
        flags=re.I,
    )
    stage, result = 0, []
    for index, part in enumerate(parts):
        if index % 2:
            if re.search(r'\bthen\b', part, re.I):
                stage += 1
        elif part.strip():
            result.append((part.strip().rstrip('.!?,').strip(), stage))
    return result


def split_explicit_clauses(text: str) -> list[str]:
    return [clause for clause, _ in split_explicit_steps(text)]


_LAMP_NUMBERS = dict(zip(('one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten'), range(1, 11)))


def lamp_number(text):
    words = normalized(text)
    return _LAMP_NUMBERS.get(words) or (int(words) if re.fullmatch(r'[1-9]\d?', words) else None)


def lamp_target(text):
    """Canonical lamp family/number, only for explicit lamp power commands."""
    words = re.sub(r'^the ', '', normalized(text))
    match = re.fullmatch(r'(.+?)\s*lamps?(?:\s*(?:number\s+)?(\d+|one|two|three|four|five|six|seven|eight|nine|ten))?', words)
    if not match:
        return None
    room = match[1].strip()
    if room in ('living', 'livingroom'):
        room = 'living room'
    number = lamp_number(match[2]) if match[2] else None
    if not room or (match[2] and number is None):
        return None
    return room, number


def _split_target_list(raw_targets: str) -> list[str]:
    items = [p.strip() for p in re.split(r'(?:,\s*and\s+|,\s+|\s+and\s+)', raw_targets.strip(), flags=re.I)]
    if len(items) < 2 or any(not item for item in items):
        return []
    return items


def expand_shared_verb_clause(clause: str) -> list[tuple[str, str | None]]:
    """Expand a single-verb multi-target clause into (primary, trailing_noun_fallback) pairs."""
    cleaned = strip_wake_and_polite(clause)
    if not cleaned:
        return []

    def _build(items: list[str], fmt, numbered_lamps=False) -> list[tuple[str, str | None]]:
        last_words = normalized(items[-1]).split()
        shared_noun = last_words[-1] if last_words and last_words[-1] in _SHARED_NOUNS else None
        out = []
        lamp_family = None
        for idx, item in enumerate(items):
            if numbered_lamps:
                named = lamp_target(item)
                number = lamp_number(item)
                if number and lamp_family:
                    item = f'{lamp_family} lamp {number}'
                else:
                    lamp_family = named[0] if named and named[1] is not None else None
            primary = fmt(item)
            fallback = None
            if idx < len(items) - 1 and shared_noun:
                words = normalized(item).split()
                if words and words[-1] not in _SHARED_NOUNS:
                    fallback = fmt(f'{item} {shared_noun}')
            out.append((primary, fallback))
        return out

    m = re.fullmatch(r'(turn|switch)\s+(on|off)\s+(.+)', cleaned, flags=re.I)
    if m:
        items = _split_target_list(m.group(3))
        if items:
            return _build(items, lambda t: f'{m.group(1)} {m.group(2)} {t}', numbered_lamps=True)

    m = re.fullmatch(r'(turn|switch)\s+(.+?)\s+(on|off)', cleaned, flags=re.I)
    if m:
        items = _split_target_list(m.group(2))
        if items:
            return _build(items, lambda t: f'{m.group(1)} {t} {m.group(3)}', numbered_lamps=True)

    m = re.fullmatch(r'(open|close|shut|stop|lock|unlock|play|pause|activate|run|press)\s+(.+)', cleaned, flags=re.I)
    if m:
        items = _split_target_list(m.group(2))
        if items:
            return _build(items, lambda t: f'{m.group(1)} {t}')

    m = re.fullmatch(
        r'(set\s+(?:the\s+)?(?:brightness|speed|position|volume|temperature|color\s+temperature|value|mode|option|color)\s+of|set|dim)\s+(.+?)\s+to\s+(.+)',
        cleaned,
        flags=re.I,
    )
    if m:
        items = _split_target_list(m.group(2))
        if items:
            return _build(items, lambda t: f'{m.group(1)} {t} to {m.group(3)}')

    return [(cleaned, None)]


def _target_pattern(raw: str, entity_id: str = '', numeric: bool = False) -> str:
    parts = raw.rsplit(' ', 1)
    if len(parts) == 2 and parts[1] in _PLURAL_SUFFIXES:
        suffix_pat = _PLURAL_SUFFIXES[parts[1]]
        if entity_id.startswith('lock.') and parts[1] in ('lock', 'locks'):
            core = re.escape(parts[0]) + r'(?: ' + suffix_pat + r')?'
        else:
            core = re.escape(parts[0]) + r' ' + suffix_pat
    else:
        core = re.escape(raw)
    tail = r'(?: switch(?:es)?| lights?| smart switch(?:es)?)?' if numeric else r'(?: switch(?:es)?| lights?| smart switch(?:es)?| sensors?| locks?)?'
    return r'(?:the )?' + core + tail


@lru_cache(maxsize=4096)
def _intent_pattern(pattern):
    # Device-specific patterns otherwise evict each other from re's small global
    # cache on every inventory scan. Keep a separate bounded pattern cache.
    return re.compile(pattern)


def _intent_match(pattern, text):
    return _intent_pattern(pattern).fullmatch(text)


def intent(text, name, entity_id='', attrs=None):
    if has_negation(text):
        return None
    text = strip_wake_and_polite(text)
    # Preserve signed/decimal numbers for parameterized commands. A minus sign
    # must never silently turn a negative setpoint into a positive one.
    numeric_text = re.sub(r'[^\w.\-]+', ' ', text.casefold()).strip().rstrip('.!?')
    numeric_text = re.sub(r'^please\s+|\s+please$', '', numeric_text)
    text = normalized(text)
    text = re.sub(r'^please\s+|\s+please$', '', text)
    if has_negation(text):
        return None
    target_raw = normalized(name)
    if not target_raw: return None
    target = _target_pattern(target_raw, entity_id=entity_id, numeric=False)
    for pattern in (r'(?:turn|switch) (on|off) '+target, r'(?:turn|switch) '+target+r' (on|off)'):
        match = _intent_match(pattern, text)
        if match: return match[1], None
    # Unmatched power commands cannot match status or parameterized actions.
    if re.match(r'^(?:turn|switch)\b', text):
        return None
    if _intent_match(
        r'(?:is|are) '+target+r' (?:on|off|open|closed|shut|locked|unlocked|wet|dry|clear|occupied|detected|running|active)',
        text,
    ) or _intent_match(
        r'(?:what is|what s|whats|check|read) (?:the )?(?:status|state|level|value|reading) (?:of|in|for|at) '+target,
        text,
    ) or _intent_match(
        r'(?:what is|what s|whats) (?:the )?'+target,
        text,
    ):
        return 'status', None
    metric_match = _intent_match(
        r'(?:what is|what s|whats|check|read) (?:the )?(temperature|humidity|air quality|co2|carbon dioxide|power|energy|battery) (?:of|in|for|at) '+target,
        text,
    )
    if metric_match and _supports_metric(metric_match.group(1), target_raw, entity_id, attrs or {}):
        return 'status', None

    # Allow room-first phrasing ("what's the temperature in the bedroom?" / "how warm is the bedroom?")
    # when the entity is named "<Room> Temperature" or "<Room> Humidity".
    for metric, adj in (
        ('temperature', r'(?:warm|hot|cold|cool|chilly)'),
        ('humidity', r'humid'),
        ('air quality', None),
        ('power', None),
    ):
        suffix = ' ' + metric
        if target_raw.endswith(suffix) and len(target_raw) > len(suffix):
            room = re.escape(target_raw[:-len(suffix)].strip())
            if _intent_match(
                r'(?:what is|what s|whats|check) (?:the )?'+re.escape(metric)+r' (?:in|of|for|at) (?:the )?'+room,
                text,
            ):
                return 'status', None
            if adj and _intent_match(r'how '+adj+r' is (?:it in )?(?:the )?'+room, text):
                return 'status', None

    match = _intent_match(r'(open|close|shut|stop|lock|unlock|play|pause|activate|run|press) '+target, text)
    if match: return {'run': 'activate', 'shut': 'close'}.get(match[1], match[1]), None
    clean = numeric_text
    numeric_raw = re.sub(r'[^\w.\-]+', ' ', name.casefold()).strip()
    numeric_target = _target_pattern(numeric_raw, entity_id=entity_id, numeric=True)
    number = r'(-?\d+(?:\.\d+)?)'
    if entity_id.startswith('climate.'):
        side = r'(heat|heating|cool|cooling)(?: setpoint| target| temperature)?'
        for pattern in (r'set '+numeric_target+r' '+side+r' to '+number+r'(?: degrees)?',
                        r'set (?:the )?'+side+r' (?:of|on|for) '+numeric_target+r' to '+number+r'(?: degrees)?',
                        r'set (?:the )?'+side+r' to '+number+r'(?: degrees)?'):
            match = _intent_match(pattern, clean)
            if match:
                return ('heating_temperature' if match[1].startswith('heat') else 'cooling_temperature'), float(match[2])
    match = _intent_match(r'set '+numeric_target+r' to '+number+r' degrees', clean)
    if match: return 'temperature', float(match[1])
    for key, prefix in [('level', r'set '), ('brightness', r'dim '), ('brightness', r'set (?:the )?brightness of '), ('speed', r'set (?:the )?speed of '),
                        ('position', r'set (?:the )?position of '), ('volume', r'set (?:the )?volume of ')]:
        match = _intent_match(prefix+numeric_target+r' to '+number+r'(?: percent)?', clean)
        if match: return key, float(match[1])
    for key, prefix in [('temperature', 'temperature'), ('color_temperature', 'color temperature'), ('value', 'value')]:
        match = _intent_match(r'set (?:the )?'+prefix+r' of '+numeric_target+r' to '+number+r'(?: degrees| kelvin)?', clean)
        if match: return key, float(match[1])
    match = _intent_match(r'set (?:the )?(mode|option) of '+target+r' to (.+)', text)
    if match: return match[1], match[2]
    match = _intent_match(r'set (?:the )?temperature range of '+numeric_target+r' to '+number+r' (?:to|and) '+number+r'(?: degrees)?', clean)
    if match: return 'temperature_range', [float(match[1]), float(match[2])]
    match = _intent_match(r'set (?:the )?color of '+target+r' to (red|green|blue|white|orange|yellow|purple)', text)
    if match: return 'color', dict(red='#ff0000', green='#00ff00', blue='#0000ff', white='#ffffff', orange='#ff8000', yellow='#ffff00', purple='#800080')[match[1]]
    return None


def action_payload(entity_id, attrs, action, value):
    control = next((c for c in controls(entity_id, attrs) if c['key'] == action), None)
    if not control: raise ValueError('This action is not supported by the device in Home Assistant.')
    body = dict(entity_id=entity_id)
    kind = control.get('kind')
    if kind in ('number', 'range'):
        values = value if kind == 'range' and isinstance(value, list) and len(value) == 2 else [value]
        if kind == 'range' and len(values) != 2: raise ValueError('Enter both low and high temperatures.')
        if any(isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v)
               or not control['min'] <= v <= control['max'] for v in values):
            raise ValueError(f"Use a value from {control['min']} to {control['max']}.")
        if kind == 'range':
            if values[0] > values[1]: raise ValueError('Low temperature must not exceed high temperature.')
            body.update(target_temp_low=values[0], target_temp_high=values[1])
        else:
            temperature_action = action in ('temperature', 'heating_temperature', 'cooling_temperature')
            mode = attrs.get('hvac_mode', attrs.get('_state'))
            if temperature_action and mode == 'heat_cool':
                if action == 'temperature':
                    raise ValueError('The thermostat is in automatic mode. Say set the heat to a temperature, or set the cooling to a temperature. No settings were changed.')
                if not int(attrs.get('supported_features', 0)) & 2:
                    raise ValueError('This thermostat does not report automatic temperature range support.')
                low, high = (attrs.get(key) for key in ('target_temp_low', 'target_temp_high'))
                numbers = (low, high)
                if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in numbers) or low > high:
                    raise ValueError('I need the current heating/cooling limits. Refresh the thermostat or set an explicit range.')
                gap = attrs.get('_temperature_gap')
                if gap is None:
                    gap = 0
                if isinstance(gap, bool) or not isinstance(gap, (int, float)) or not math.isfinite(gap) or gap < 0:
                    raise ValueError('Set a nonnegative temperature gap in Manage device. Zero disables the minimum gap.')
                heating = action == 'heating_temperature'
                if heating:
                    low = value
                else:
                    high = value
                if low > high:
                    raise ValueError('Heating cannot exceed cooling. Change the other setpoint first. No settings were changed.')
                if round(high-low, 6) < round(gap, 6):
                    limit = high-gap if heating else low+gap
                    raise ValueError(f'To keep the {gap:g} degree gap, set {"heating at or below" if heating else "cooling at or above"} {limit:g} degrees, or change the other setpoint first. No settings were changed.')
                if not control['min'] <= low <= high <= control['max']:
                    raise ValueError('That target cannot keep the saved heating/cooling gap within this thermostat\'s limits. Choose another target or adjust the gap.')
                body.update(target_temp_low=low, target_temp_high=high)
                return control, body
            if action in ('heating_temperature', 'cooling_temperature') and mode != ('heat' if action == 'heating_temperature' else 'cool'):
                raise ValueError('Choose the thermostat\'s heating or cooling mode first, or use automatic heat/cool mode. No mode was changed.')
            if temperature_action and entity_id.startswith('climate.') and not int(attrs.get('supported_features', 0)) & 1:
                raise ValueError('This thermostat only accepts a temperature range in its current mode.')
            if action in ('brightness', 'speed', 'position', 'color_temperature') and value != int(value):
                raise ValueError('Use a whole number for this control.')
            body[control['field']] = value/100 if action == 'volume' else value
    elif kind == 'select':
        matches = [v for v in control['options'] if isinstance(value, str) and normalized(v) == normalized(value)]
        if len(matches) != 1: raise ValueError('Choose one of the options currently offered by Home Assistant.')
        body[control['field']] = matches[0]
    elif kind == 'color':
        if not isinstance(value, str) or not re.fullmatch(r'#[a-fA-F0-9]{6}', value): raise ValueError('Choose a valid color.')
        body[control['field']] = [int(value[i:i+2], 16) for i in (1, 3, 5)]
    elif value is not None:
        raise ValueError('This control does not accept a value.')
    return control, body
