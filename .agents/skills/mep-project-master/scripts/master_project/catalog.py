"""Mechanical categories, engineering fields and units for the procurement route.

Everything project-neutral lives in assets/config/equipment-catalog.json, so a new
equipment family, column alias or specification section needs no code change.
"""
from functools import lru_cache
import json
import math
import re
import unicodedata

from .common import HOME

PATH = HOME / 'assets/config/equipment-catalog.json'
OTHER = {'id': 'other', 'name': 'Other Mechanical Items', 'name_ar': 'بنود أخرى', 'group': 'Other', 'kind': 'equipment',
         'discipline': 'Mechanical', 'tags': [], 'csi': [], 'titles': [], 'key_fields': [], 'cooling': False, 'motor': False,
         'columns': ['subtype', 'size', 'material', 'cooling_capacity', 'airflow', 'flow', 'motor_power', 'voltage', 'location']}


@lru_cache(maxsize=1)
def load():
    data = json.loads(PATH.read_text(encoding='utf-8'))
    for entry in data['categories']:
        entry['_en'] = [re.compile(p, re.I) for p in entry['en']]
        entry['_ar'] = [re.compile('(?<![ء-ي])(?:و|ال|وال|ل|لل|ب|بال)?' + p, re.I) for p in entry['ar']]
        entry['_titles'] = [re.compile(p, re.I) for p in entry['titles']]
    for entry in data['general_sections']:
        entry['_titles'] = [re.compile(p, re.I) for p in entry['title']]
    data['by_id'] = {c['id']: c for c in data['categories']}
    data['by_id']['other'] = OTHER
    prefixes = {}
    for entry in data['categories']:
        for prefix in entry['tags']:
            prefixes.setdefault(prefix, entry['id'])
    data['prefixes'] = prefixes
    return data


def category(identity):
    return load()['by_id'].get(identity, OTHER)


def expand_scope(names):
    """A scope may name a category, its English/Arabic label, or a whole group."""
    if not names:
        return None
    result = set()
    for name in names:
        wanted = str(name).strip().casefold()
        hits = {c['id'] for c in load()['by_id'].values()
                if wanted in (c['id'].casefold(), c['name'].casefold(), c['name_ar'], c['group'].casefold())}
        if not hits and wanted in ('تكييفات', 'تكييف', 'ac', 'air conditioners'):
            hits = {c['id'] for c in load()['categories'] if c['group'] == 'Air Conditioning'}
        if not hits:
            raise ValueError('Unknown category or group: ' + str(name) + '. Available: ' +
                             ', '.join(sorted(load()['by_id'])))
        result |= hits
    return result


# ---------------------------------------------------------------- classification

_TAIL = re.compile(r'\b(?:complete with|comes? with|c/w|including|includes?|inclusive of|with|w/|for|suitable for|to suit|connected to|'
                   r'as per|according to|serving|from|and all)\b|شامل|بما في ذلك|متضمن|مع جميع|لزوم|طبقا', re.I)


# "Supplying, installing, connecting and testing of ..." says nothing about the item itself.
_LEAD = re.compile(r'^\W*(?:(?:supply(?:ing)?|furnish(?:ing)?|provid(?:e|ing)|deliver(?:y|ing)?|install(?:ing|ation)?|erect(?:ing|ion)?|fix(?:ing)?|connect(?:ing|ion)?|'
                   r'test(?:ing)?|commission(?:ing)?|programm?(?:ing)?|and|of|for)\b[\s,/&]*)+', re.I)
_ACCESSORY = {'fitting', 'flange', 'gasket', 'bolt', 'coupling', 'support', 'valve', 'insulation', 'instrument', 'controls', 'non_mechanical'}


def standalone(text):
    """A complete BOQ item ("Supplying and installing ...") rather than a size line under one."""
    text = str(text or '')
    return len(text) > 60 and bool(re.match(r'\W*(?:supply|furnish|provi|deliver|install|توريد|ت[وو]ريد)', text, re.I))


def _hits(text):
    found = []
    for entry in load()['categories']:
        for pattern in entry['_en']:
            found += [(m.start(), m.end(), entry['id'], 'en') for m in pattern.finditer(text)]
        for pattern in entry['_ar']:
            found += [(m.start(), m.end(), entry['id'], 'ar') for m in pattern.finditer(text)]
    # A longer phrase wins over the words inside it: "fan coil unit" over "fan".
    return [h for h in found if not any(o[0] <= h[0] and h[1] <= o[1] and o[1] - o[0] > h[1] - h[0] for o in found)]


def classify(text):
    """Category of one BOQ/schedule description, or 'other'.

    English names end with the thing itself ("pipe insulation" is insulation);
    Arabic names start with it. Accessories after "complete with / for / شامل" are
    ignored unless nothing else identifies the item.
    """
    text = unicodedata.normalize('NFKC', str(text or '')).strip()
    if not text:
        return 'other'
    text = _LEAD.sub('', text) or text
    head = _TAIL.split(text, maxsplit=1)[0]
    segments = [s for s in re.split(r'[,;:\n.،؛]\s+|\s[-–—]\s', head) if s.strip()]
    for piece in segments + [head, text]:
        hits = _hits(piece)
        if piece is text and piece != head:
            hits = [h for h in hits if h[2] not in _ACCESSORY]  # "... including fittings and valves" is not a fitting.
        if any(h[2] != 'non_mechanical' for h in hits):
            hits = [h for h in hits if h[2] != 'non_mechanical' or h[1] == max(x[1] for x in hits)]
        if hits:
            if any(h[3] == 'en' for h in hits):
                english = [h for h in hits if h[3] == 'en']
                return max(english, key=lambda h: (h[1], h[1] - h[0]))[2]
            return min(hits, key=lambda h: (h[0], -(h[1] - h[0])))[2]
    return 'other'


def classify_tag(tag):
    text = unicodedata.normalize('NFKC', str(tag or '')).strip().upper()
    match = re.match(r'[A-Z]+', text)
    if not match or not re.search(r'\d', text):
        return 'other'
    return load()['prefixes'].get(match.group(), 'other')


def title_categories(text):
    """Every category a specification heading can be about."""
    text = str(text or '')
    result = {h[2] for h in _hits(text)} - {'non_mechanical'}
    for entry in load()['categories']:
        if any(p.search(text) for p in entry['_titles']):
            result.add(entry['id'])
    return result


# ---------------------------------------------------------------- tags

TAG = re.compile(r'^[A-Z]{1,8}(?:[-_/. ]?[A-Z0-9]{1,8}){0,4}$')
_NOT_TAG = re.compile(r'^(?:DN|PN|SCH|NPS|IP|IE|R|FM|UL|ISO|BS|EN|REV|NO|TYPE|LEVEL|FLOOR|ROOM)[-_. ]?\d', re.I)


def looks_like_tag(value, strict=False):
    text = unicodedata.normalize('NFKC', str(value or '')).strip().upper()
    if not text or len(text) > 40 or not re.search(r'\d', text) or _NOT_TAG.match(text):
        return False
    text = re.split(r'\s*(?:,|&|~|\bTO\b|/)\s*', text)[0].strip()
    if not TAG.match(text):
        return False
    prefix = re.match(r'[A-Z]+', text).group()
    return prefix in load()['prefixes'] or (not strict and len(prefix) >= 2)


def canonical_tag(value):
    """AHU-01, AHU 1 and AHU_001 are one reference; AHU-01A is another."""
    text = unicodedata.normalize('NFKC', str(value or '')).upper()
    parts = re.findall(r'[A-Z]+|\d+|[^\W\d_A-Z]+', text)
    return '-'.join(p.lstrip('0') or '0' if p.isdigit() else p for p in parts)


def expand_tags(value):
    """Split an explicit range/list ("AHU-01 to 04", "P-1A/B", "EF-1, 2 & 3")."""
    text = unicodedata.normalize('NFKC', str(value or '')).strip()
    upper = text.upper()
    match = re.fullmatch(r'(.*?[A-Z][-_. ]?)(\d+)\s*(?:TO|~|THRU|THROUGH|–|—|الى|إلى|\s-\s)\s*(?:(.*?[A-Z][-_. ]?)?)(\d+)', upper)
    if match and (not match.group(3) or canonical_tag(match.group(3)) == canonical_tag(match.group(1))):
        first, last = int(match.group(2)), int(match.group(4))
        if 0 < last - first < 300:
            width = len(match.group(2))
            return [match.group(1) + str(n).zfill(width) for n in range(first, last + 1)]
    suffix = re.fullmatch(r'(.*\d)([A-F])((?:\s*[/,&]\s*[A-F])+)', upper)
    if suffix:
        return [suffix.group(1) + letter for letter in re.findall(r'[A-F]', suffix.group(2) + suffix.group(3))]
    pieces = [p.strip() for p in re.split(r'\s*[,&\n/]\s*|\s+AND\s+', upper) if p.strip()]
    if len(pieces) > 1 and looks_like_tag(pieces[0]):
        base = re.match(r'(.*?)(\d+[A-Z]?)$', pieces[0])
        result = []
        for piece in pieces:
            if re.fullmatch(r'\d+[A-Z]?', piece) and base:
                result.append(base.group(1) + piece)
            elif looks_like_tag(piece):
                result.append(piece)
            else:
                return [text]
        return result
    return [text]


# ---------------------------------------------------------------- headers and values

def words(value):
    text = unicodedata.normalize('NFKC', str(value or '')).casefold()
    text = re.sub(r"[.'’`]", '', text) if re.fullmatch(r"(?:\w\.)+\w?\.?|.*\b(?:no|qty|ext|temp)\..*", text) else text
    return re.findall(r'[^\W_]+', text, flags=re.UNICODE)


_UNIT_TABLE = {
    'power': {'w': 1, 'watt': 1, 'watts': 1, 'kw': 1000, 'kwr': 1000, 'kwc': 1000, 'kwth': 1000, 'kwe': 1000, 'mw': 1e6, 'tr': 3516.853,
              'ton': 3516.853, 'tons': 3516.853, 'rt': 3516.853, 'tonr': 3516.853, 'tonsr': 3516.853, 'usrt': 3516.853, 'طن': 3516.853,
              'طنتبريد': 3516.853, 'btu/h': .29307107, 'btuh': .29307107, 'btu/hr': .29307107, 'btu': .29307107, 'mbh': 293.07107,
              'kbtu/h': 293.07107, 'kcal/h': 1.163, 'kcal/hr': 1.163, 'كيلووات': 1000, 'كيلوواط': 1000},
    'motor': {'hp': 745.699872, 'bhp': 745.699872, 'حصان': 745.699872},
    'flow': {'m3/s': 1, 'l/s': .001, 'lps': .001, 'ls': .001, 'm3/h': 1 / 3600, 'm3/hr': 1 / 3600, 'cmh': 1 / 3600, 'cum/h': 1 / 3600,
             'm3h': 1 / 3600, 'l/min': 1 / 60000, 'lpm': 1 / 60000, 'l/h': 1 / 3.6e6, 'm3/min': 1 / 60, 'cmm': 1 / 60,
             'cfm': 4.719474432e-4, 'gpm': 6.30901964e-5, 'usgpm': 6.30901964e-5, 'igpm': 7.57681667e-5},
    'pressure': {'pa': 1, 'kpa': 1000, 'mpa': 1e6, 'bar': 1e5, 'barg': 1e5, 'mbar': 100, 'psi': 6894.757, 'psig': 6894.757,
                 'inwg': 249.08891, 'inwc': 249.08891, 'inh2o': 249.08891, 'mmwg': 9.80665, 'mmh2o': 9.80665, 'mmaq': 9.80665},
    'head': {'m': 9806.65, 'mwc': 9806.65, 'mh2o': 9806.65, 'mwg': 9806.65, 'ft': 2989.0669, 'fth2o': 2989.0669, 'ftwg': 2989.0669,
             'kpa': 1000, 'pa': 1, 'bar': 1e5, 'psi': 6894.757},
    'length': {'mm': .001, 'cm': .01, 'm': 1, 'in': .0254, 'inch': .0254, 'inches': .0254, '"': .0254, 'ft': .3048, 'lm': 1, 'rm': 1,
               'mr': 1, 'rmt': 1, 'مم': .001, 'متر': 1, 'مط': 1},
    'area': {'m2': 1, 'sqm': 1, 'ft2': .09290304, 'sqft': .09290304, 'متر2': 1, 'م2': 1},
    'volume': {'l': .001, 'ltr': .001, 'ltrs': .001, 'litre': .001, 'litres': .001, 'liter': .001, 'liters': .001, 'm3': 1, 'cum': 1,
               'gal': .003785412, 'usg': .003785412, 'ig': .00454609, 'لتر': .001, 'م3': 1},
    'mass': {'kg': 1, 'kgs': 1, 'g': .001, 't': 1000, 'ton': 1000, 'tons': 1000, 'lb': .45359237, 'lbs': .45359237, 'كجم': 1, 'طن': 1000},
    'voltage': {'v': 1, 'volt': 1, 'volts': 1, 'kv': 1000}, 'current': {'a': 1, 'amp': 1, 'amps': 1, 'ka': 1000},
    'frequency': {'hz': 1}, 'speed': {'rpm': 1}, 'temperature': {'c': 1, 'degc': 1},
    'count': {u: 1 for u in ('no', 'nos', 'nr', 'nrs', 'ea', 'each', 'pc', 'pcs', 'piece', 'pieces', 'unit', 'units', 'set', 'sets', 'number',
                             'item', 'عدد', 'قطعة', 'قطعه', 'وحدة', 'وحده', 'بالعدد', 'طقم')},
}
_LUMP = {'ls', 'lumpsum', 'lot', 'job', 'sum', 'مقطوعية', 'مقطوعيه', 'بالمقطوعية'}


def unit_key(unit):
    text = unicodedata.normalize('NFKC', str(unit or '')).casefold().strip()
    text = text.replace('°', 'deg').replace('³', '3').replace('²', '2').replace('^', '').replace('per', '/') if text else ''
    return re.sub(r'[\s._()\-]+', '', text)


def is_unit(text):
    key = unit_key(text)
    return bool(key) and (key in _LUMP or any(key in table for table in _UNIT_TABLE.values()))


def quantity_unit(text):
    """True for a BOQ unit of measure (no, m, m2, kg, LS ...)."""
    key = unit_key(text)
    return key in _LUMP or any(key in _UNIT_TABLE[d] for d in ('count', 'length', 'area', 'volume', 'mass'))


def number(value):
    """First number of a written value with its trailing unit: '1,200 L/s' -> (1200.0, 'L/s')."""
    if isinstance(value, bool) or value is None:
        return None, None
    if isinstance(value, (int, float)):
        return (float(value), None) if math.isfinite(value) else (None, None)
    text = unicodedata.normalize('NFKC', str(value)).strip()
    match = re.fullmatch(r'([+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[+-]?\d+(?:\.\d+)?|[+-]?\.\d+)\s*(.*)', text, re.S)
    if not match:
        return None, None
    rest = match.group(2).strip()
    if rest and not re.match(r'^[^\d]{1,16}$', rest):
        return None, None
    return float(match.group(1).replace(',', '')), rest or None


def field_info(field):
    return load()['fields'].get(field, {'label': field.replace('_', ' ').capitalize(), 'dimension': None, 'unit': None, 'aliases': []})


def base_value(field, value, unit=None):
    """(dimension, SI value) or None when the number or its unit is not established."""
    amount, inline = number(value)
    if field == 'voltage' and amount is None:
        match = re.search(r'\d{3}', str(value))
        return ('voltage', float(match.group())) if match else None
    if amount is None:
        return None
    key = unit_key(unit or inline)
    dimension = field_info(field)['dimension']
    if field == 'quantity':
        for name in ('count', 'length', 'area', 'volume', 'mass'):
            if key in _UNIT_TABLE[name]:
                return name, amount * _UNIT_TABLE[name][key]
        return None
    if field in ('motor_power', 'power_input') and key in _UNIT_TABLE['motor']:
        return 'power', amount * _UNIT_TABLE['motor'][key]
    if dimension and key in _UNIT_TABLE.get(dimension, {}):
        return dimension, amount * _UNIT_TABLE[dimension][key]
    return None


TOLERANCE = {'cooling_capacity': .03, 'sensible_capacity': .03, 'heating_capacity': .03, 'airflow': .03, 'fresh_air': .03,
             'flow': .03, 'head': .03, 'esp': .03, 'motor_power': .02, 'power_input': .03, 'current': .03, 'volume': .02, 'weight': .05}


def compare(field, left, right):
    """'same', 'differ' or 'incomparable' for two written facts of one field."""
    if field == 'size':
        a, b = (re.sub(r'[^\w./"]+', '', str(f['value']).casefold()).removeprefix('dn') for f in (left, right))
        a, b = (re.sub(r'(?:mm)$', '', x) for x in (a, b))
        return 'same' if a == b else 'differ'
    a, b = base_value(field, left['value'], left.get('unit')), base_value(field, right['value'], right.get('unit'))
    if a and b:
        if a[0] != b[0]:
            return 'incomparable'
        allowed = max(abs(a[1]), abs(b[1])) * TOLERANCE.get(field, 1e-6)
        return 'same' if abs(a[1] - b[1]) <= allowed + 1e-12 else 'differ'
    x, y = number(left['value'])[0], number(right['value'])[0]
    units = [unit_key(f.get('unit') or number(f['value'])[1]) for f in (left, right)]
    if x is not None and y is not None:
        if units[0] == units[1] or not all(units):
            if x == y:
                return 'same'
            # Two quantities or two equal-unit numbers are a real difference; a missing unit on one side is not comparable.
            return 'differ' if units[0] == units[1] or field == 'quantity' else 'incomparable'
        return 'incomparable'
    if (x is None) != (y is None) and field_info(field)['dimension']:
        return 'incomparable'
    normal = [re.sub(r'[\W_]+', '', str(f['value']).casefold(), flags=re.UNICODE) for f in (left, right)]
    return 'same' if normal[0] == normal[1] else 'differ'


def in_unit(field, value, unit, target):
    """Convert for display; None when not safely convertible."""
    base = base_value(field, value, unit)
    table = _UNIT_TABLE.get(base[0], {}) if base else {}
    return base[1] / table[unit_key(target)] if base and unit_key(target) in table else None


@lru_cache(maxsize=1)
def _aliases():
    exact, several = {}, []
    for name, info in load()['fields'].items():
        for alias in info['aliases']:
            tokens = tuple(words(alias))
            exact.setdefault(tokens, name)
            if len(tokens) > 1:
                several.append((frozenset(tokens), len(tokens), name))
    several.sort(key=lambda row: -row[1])
    return exact, several


# Headers that mean different things in different offices; the column's own values decide.
AMBIGUOUS = {'unit', 'units', 'type', 'equipment', 'equipments', 'system', 'no', 'code', 'ref', 'item', 'items', 'name', 'reference',
             'symbol', 'id', 'label', 'unit type', 'البند', 'بند', 'رقم', 'رمز', 'كود', 'النوع', 'نوع', 'المعدة', 'الجهاز', 'وحدة', 'عدد'}


def split_header(text):
    """('Cooling Capacity', 'kW') from 'Cooling Capacity (kW)' or 'Cooling capacity kW'."""
    raw = re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', str(text or ''))).strip()
    match = re.search(r'\s*[(\[]([^)\]]+)[)\]]\s*$', raw)
    if match and match.start() > 0:
        return raw[:match.start()].strip(), match.group(1).strip()
    match = re.fullmatch(r'(.+?)[\s,/:-]+([A-Za-z0-9"³²/.°]{1,8})', raw)
    if match and is_unit(match.group(2)) and unit_key(match.group(2)) not in ('no', 'unit', 'units', 'item', 'set', 'sets', 'number', 'c', 'a', 'v', 't', 'g', 'l'):
        return match.group(1).strip(), match.group(2)
    return raw, None


def resolve_header(text):
    """(field or None, unit, certainty 0..3). Ambiguous office words return ('?', ...)."""
    base, unit = split_header(text)
    tokens = words(base)
    if not tokens or len(tokens) > 9:
        return None, unit, 0
    exact, several = _aliases()
    joined = ' '.join(tokens)
    if joined in AMBIGUOUS:
        return '?', unit, 1
    for candidate in (tuple(tokens), tuple(words(text))):
        if candidate in exact:
            return exact[candidate], unit, 3
    squeezed = ''.join(tokens)
    for alias, name in exact.items():
        if len(alias) == 1 and alias[0] == squeezed and len(squeezed) > 2:
            return name, unit, 3
    present = set(tokens)
    for alias, size, name in several:
        if alias <= present and len(tokens) <= size + 3:
            return name, unit, 2
    key = unit_key(unit or (base if is_unit(base) else ''))
    if key:
        if key in _UNIT_TABLE['flow']:
            if present & {'fresh', 'outside', 'outdoor'}:
                return 'fresh_air', unit or base, 1
            return ('flow' if present & {'water', 'pump', 'chw', 'chilled'} else 'airflow'), unit or base, 1
        if key in _UNIT_TABLE['power'] and present & {'fan', 'motor', 'pump'}:
            return 'motor_power', unit, 1
        if key in _UNIT_TABLE['power'] and present & {'cooling', 'total'} and not present & {'heating', 'sensible'}:
            return 'cooling_capacity', unit, 1
        if key in _UNIT_TABLE['pressure'] and present & {'fan', 'static', 'external', 'ext'}:
            return 'esp', unit, 1
    return None, unit, 0


def settle_capacity(category_id, unit):
    """What a bare 'Capacity' column means, from its unit first and the equipment second."""
    key = unit_key(unit)
    entry = category(category_id)
    if key in _UNIT_TABLE['flow']:
        return 'flow' if category_id in ('pump', 'fire_pump', 'cooling_tower') else 'airflow'
    if entry['cooling'] and (not key or key in _UNIT_TABLE['power'] or key in _UNIT_TABLE['motor']):
        return 'cooling_capacity'
    if category_id in ('tank', 'water_heater', 'vessel') and (not key or key in _UNIT_TABLE['volume']):
        return 'volume'
    if category_id in ('pump', 'fire_pump') and not key:
        return 'flow'
    if category_id in ('fan', 'vav') and not key:
        return 'airflow'
    if key in _UNIT_TABLE['power'] and category_id == 'other':
        return 'cooling_capacity'
    return 'capacity'


# ---------------------------------------------------------------- facts written inside a description

_NUM = r'(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)'
_MATERIALS = [r'(?:seamless )?black steel', r'galvani[sz]ed (?:seamless )?(?:iron|steel)', r'seamless (?:carbon )?steel', r'polypropylene', r'polyethylene', r'stainless steel', r'carbon steel', r'mild steel', r'copper', r'u?pvc',
              r'ppr?(?:-?r)?\b', r'hdpe', r'cast iron', r'ductile iron', r'bronze', r'brass', r'alumin(?:i)?um', r'rock ?wool',
              r'fib(?:er|re) ?glass', r'elastomeric', r'grp', r'pex\b', r'gi\b']


def facts_in_text(text, category_id):
    """Only literal values printed in the description; never an engineering inference."""
    text = unicodedata.normalize('NFKC', str(text or ''))
    entry = category(category_id)
    found = {}

    def take(field, pattern, unit_group=2):
        match = re.search(pattern, text, re.I)
        if match and field not in found:
            found[field] = {'value': float(match.group(1).replace(',', '')) if '.' in match.group(1) else int(match.group(1).replace(',', '')),
                            'unit': match.group(unit_group).strip(), 'excerpt': match.group(0).strip()}
    if entry['cooling']:
        take('cooling_capacity', _NUM + r'\s*(TR\b|tons? of refrigeration|tons?\b|RT\b|kW\b|BTU(?:/hr?|H)?\b|MBH\b|طن)')
        if 'cooling_capacity' not in found:
            take('nominal_hp', _NUM + r'\s*(HP\b|حصان)')
    elif entry['motor']:
        take('motor_power', _NUM + r'\s*(kW\b|HP\b|حصان)')
    if category_id in ('pump', 'fire_pump'):
        take('flow', _NUM + r'\s*(L/s\b|LPS\b|m3/hr?\b|GPM\b|L/min\b|LPM\b)')
        match = re.search(_NUM + r'\s*(?:m\b|meters?|metres?)\s*(?:of\s+)?head|head\s*(?:of\s*)?[:=]?\s*' + _NUM + r'\s*m\b', text, re.I)
        if match:
            found['head'] = {'value': float(match.group(1) or match.group(2)), 'unit': 'm', 'excerpt': match.group(0)}
        elif not re.search(r'\bclass\b|\brat(?:ing|ed)\b|\bPN\b', text, re.I):
            take('head', _NUM + r'\s*(PSI\b|bar\b|kPa\b)')
    elif entry['kind'] == 'equipment':
        take('airflow', _NUM + r'\s*(CFM\b|L/s\b|LPS\b|CMH\b|m3/hr?\b)')
    if category_id in ('tank', 'water_heater', 'vessel'):
        take('volume', _NUM + r'\s*(m3\b|lit(?:re|er)s?\b|L\b|gallons?\b|لتر)')
    if entry['kind'] == 'material' or category_id in ('air_outlet', 'damper', 'attenuator'):
        for field, pattern in (('pressure_class', r'\bPN\s?\d+\b|\bclass\s?\d+\b|\b\d{3}\s?psi\b'), ('pipe_schedule', r'\bsch(?:edule)?\.?\s?\d+\b')):
            match = re.search(pattern, text, re.I)
            if match:
                found[field] = {'value': match.group(0), 'unit': None, 'excerpt': match.group(0)}
        match = re.search(_NUM + r'\s*mm\.?\s*(?:thick(?:ness)?|thk)|(?:thick(?:ness)?|thk|سمك)\s*(?:of\s*|:\s*)?' + _NUM + r'\s*(?:mm|مم)', text, re.I)
        if match:
            found['thickness'] = {'value': float(match.group(1) or match.group(2)), 'unit': 'mm', 'excerpt': match.group(0)}
        elif category_id == 'insulation':
            if not re.search(r'\b(?:nom|dia|diam|diameter|bore)\b|mm\W*pip', text, re.I):  # "15 mm dia. piping" is the pipe, not the insulation.
                take('thickness', _NUM + r'\s*(mm|مم)')
        if category_id == 'insulation':
            match = re.search(_NUM + r'\s*mm(?=\W*(?:nom\W*)?(?:dia|pip|bore|o\.?d))', text, re.I)
            if match:
                found['size'] = {'value': match.group(0).strip(), 'unit': None, 'excerpt': match.group(0).strip()}
        else:
            match = re.search(r'\bDN\s?\d+\b|\b\d+\s*[x×]\s*\d+(?:\s*mm)?|(?<![\d.])\d+(?:\.\d+|[- ]\d/\d|/\d)?\s*(?:mm|inch(?:es)?|"|مم|بوص[ةه])(?!\s*thick)(?=\W|$)', text, re.I)
            if match and (not found.get('thickness') or match.group(0) not in found['thickness']['excerpt']):
                found['size'] = {'value': match.group(0).strip(), 'unit': None, 'excerpt': match.group(0).strip()}
        written = [m for p in _MATERIALS for m in [re.search(r'\b' + p, text, re.I)] if m]
        if written:
            match = min(written, key=lambda m: (m.start(), -m.end()))
            found['material'] = {'value': match.group(0), 'unit': None, 'excerpt': match.group(0)}
    return found


def facts_in_parent(text, category_id):
    """What the description above the size lines says about all of them ("seamless black steel piping, including ...")."""
    text = _LEAD.sub('', unicodedata.normalize('NFKC', str(text or '')))
    whole, head = (facts_in_text(t, category_id) for t in (text, _TAIL.split(text, maxsplit=1)[0]))
    # The material is the main one, not that of the hangers listed after "including".
    return {**{f: v for f, v in whole.items() if f in ('pressure_class', 'pipe_schedule')}, **{f: v for f, v in head.items() if f == 'material'}}
