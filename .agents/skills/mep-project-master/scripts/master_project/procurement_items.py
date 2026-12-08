"""Items, conflicts and decisions projected from stored evidence.

Items are computed from the current records every time, with stable IDs, so a corrected
file or a new decision takes effect at once. Only evidence and decisions are stored.
"""
from collections import defaultdict
import json
import re
import uuid

from .common import encoded, key, now
from . import catalog, spec_sections
from .tables import row_category

TABLES = {
    'master_procurement_sources': '''id TEXT PRIMARY KEY, project_id TEXT NOT NULL, file_id TEXT NOT NULL,
 source_sha TEXT NOT NULL, basis TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL''',
}
DECISION, SPEC_CHOICE = 'procurement_decision_v2', 'procurement_spec_choice_v1'
ASSOCIATION, INTERPRETATION = 'procurement_association_v2', 'procurement_interpretation_v1'
DISPOSITIONS = ('select_source', 'user_value', 'supplier_to_propose', 'not_required', 'leave_unresolved', 'unit')
SETTLED = {'select_source', 'user_value', 'supplier_to_propose', 'not_required'}
PREFERENCE = {'schedule': 0, 'boq': 1, 'unclassified': 2, 'datasheet': 3, 'drawing': 4, 'specification': 5, 'bms': 6, 'electrical': 7}
DESCRIPTIVE = {'description', 'item_type', 'tag', 'item_number', 'identity_kind', 'quantity_unit', 'remarks', 'location', 'floor', 'building',
               'scope', 'unit_rate', 'amount', 'capacity'}
SOFT = {'service', 'subtype', 'control', 'duty', 'filter', 'sound', 'water_temps', 'manufacturer', 'model', 'dimensions', 'neck_size',
        'connection', 'phase', 'eer', 'efficiency', 'density', 'facing', 'body_material'}
INTERFACE = {'motor_power', 'power_input', 'voltage', 'phase', 'frequency', 'current', 'quantity', 'cooling_capacity', 'airflow', 'flow', 'head', 'control', 'duty'}
INTERFACE_NOISE = re.compile(r'outlet|socket|\bspur\b|cable|wir(?:e|ing)\b|conduit|module|detector|isolator|breaker|receptacle|\bpoint\b', re.I)
UNIT_OPTIONAL = {'voltage', 'frequency', 'speed', 'ambient', 'quantity'}


# ---------------------------------------------------------------- storage

def schema(conn):
    for table, definition in TABLES.items():
        conn.execute('CREATE TABLE IF NOT EXISTS ' + table + '(' + definition + ')')
        for operation in ('UPDATE', 'DELETE'):
            conn.execute('CREATE TRIGGER IF NOT EXISTS ' + table + '_' + operation + ' BEFORE ' + operation + ' ON ' + table +
                         " BEGIN SELECT RAISE(ABORT,'Append-only procurement history'); END")
        conn.execute('CREATE TRIGGER IF NOT EXISTS ' + table + '_INSERT BEFORE INSERT ON ' + table +
                     " WHEN EXISTS(SELECT 1 FROM " + table + " WHERE id=NEW.id) BEGIN SELECT RAISE(ABORT,'Immutable procurement ID'); END")
    conn.commit()


def insert(conn, table, values):
    if conn.execute('SELECT 1 FROM ' + table + ' WHERE id=?', (values['id'],)).fetchone():
        return
    names = list(values)
    conn.execute('INSERT INTO ' + table + '(' + ','.join(names) + ') VALUES(' + ','.join('?' for _ in names) + ')', [values[k] for k in names])


def audit(conn, cfg, action, payload, actor='Main Agent', reason='Requested mechanical procurement workflow'):
    event = {'id': uuid.uuid4().hex, 'project_id': cfg['project_id'], 'scope_id': cfg.get('scope', {}).get('id', 'project'),
             'action': action, 'actor': actor, 'reason': reason, 'payload_json': encoded(payload), 'created_at': now()}
    insert(conn, 'master_operator_events', event)
    return event['id']


def history(conn, cfg, action):
    return [json.loads(r[0]) for r in conn.execute(
        'SELECT payload_json FROM master_operator_events WHERE project_id=? AND action=? ORDER BY rowid', (cfg['project_id'], action))]


def core_fact(conn, record_id):
    """One stored record with a verifiable citation."""
    row = conn.execute('''SELECT r.*,v.filename,v.source_path,v.sha256,v.revision,v.archive_path,v.metadata_json
                       FROM records r JOIN versions v ON r.version_id=v.id WHERE r.id=?''', (record_id,)).fetchone()
    if not row:
        raise ValueError('Missing referenced evidence ' + record_id)
    raw = dict(row)
    raw['record'] = json.loads(row['payload_json'])
    source = raw['record']['source']
    raw['citation'] = {'record_id': record_id, 'filename': row['filename'], 'path': row['source_path'], 'sha256': row['sha256'],
                       'revision': row['revision'], 'archive_path': row['archive_path'], 'pdf_page': source.get('pdf_page'),
                       'sheet': source.get('sheet'), 'row': source.get('row'), 'cell': source.get('cell'), 'handle': source.get('handle'),
                       'layer': source.get('layer')}
    return raw


def load(conn, states):
    """Current records of every stored source, in source order."""
    result = []
    for state in states:
        ids = state.get('record_ids', [])
        rows = {}
        for start in range(0, len(ids), 500):
            part = ids[start:start + 500]
            for row in conn.execute("SELECT id,kind,raw_text,payload_json FROM records WHERE kind NOT IN ('page','table_row','cad_entity','cad_header') AND id IN (" +
                                    ','.join('?' * len(part)) + ')', part):
                rows[row['id']] = row
        for identity in ids:
            if identity in rows:
                row = rows[identity]
                payload = json.loads(row['payload_json'])
                result.append({'id': identity, 'kind': row['kind'], 'text': row['raw_text'], 'source': payload['source'], 'data': payload['data'],
                               'issues': payload['review']['issues'], 'state': state})
    return result


def place(record):
    """Short human locator: file, sheet, row or page."""
    source, state = record['source'], record['state']
    bits = [state['file']]
    if source.get('pdf_page'):
        bits.append('page ' + str(source['pdf_page']))
    elif source.get('sheet') and source['sheet'] != 'CSV':
        bits.append('sheet "' + source['sheet'] + '"')
    if source.get('cell'):
        bits.append('cell ' + source['cell'])
    elif source.get('row'):
        bits.append('row ' + str(source['row']))
    return ', '.join(bits)


# ---------------------------------------------------------------- grouping

def _plain(value):
    return re.sub(r'\s+', ' ', str(value if value is not None else '')).strip().casefold()


def _get(record, field):
    return record['data'].get('fields', {}).get(field, {}).get('value')


def _tag(record):
    tag = str(_get(record, 'tag') or '').strip()
    return tag if re.search(r'\w', tag) else ''


def _untagged(record, seen):
    context = record['data'].get('context', {})
    ignore = {'tag', 'quantity', 'quantity_unit', 'item_number', 'remarks'}
    attrs = sorted((f, _plain(v['value']), _plain(v.get('unit'))) for f, v in record['data']['fields'].items() if f not in ignore)
    signature = ['row', record['state']['file'], record['source'].get('sheet'), _plain(context.get('parent')), _plain(context.get('heading')), _plain(context.get('sub')), attrs]
    count = seen[encoded(signature)] = seen.get(encoded(signature), 0) + 1
    return signature + [count]


def _fact(record, field, data, role, relation='supported'):
    return {'link_id': key([record['id'], field])[:24], 'record_id': record['id'], 'field': field, 'value': data['value'], 'unit': data.get('unit'),
            'derived_from': data.get('derived_from'), 'relation': relation, 'role': role, 'file': record['state']['file'],
            'sheet': record['source'].get('sheet') if not record['source'].get('pdf_page') else None, 'place': place(record),
            'count_basis': data.get('count_basis'), 'path': record['state']['path'], 'sha256': record['state']['source_sha'],
            'archive_path': record['state'].get('archive_path')}


def field_basis(facts, field):
    """What a decision was based on; unrelated edits to the same file do not invalidate it."""
    return key(sorted([f['file'], str(f['value']), str(f.get('written_unit', f['unit']))] for f in facts if f['field'] == field))


def _component(tag, known):
    """AHU-01-SF is a part of AHU-01."""
    for size in range(tag.count('-'), 0, -1):
        head = '-'.join(tag.split('-')[:size])
        if head in known and re.match(r'[A-Z]', tag[len(head) + 1:]):
            return head
    return None


def _interface_targets(record, known):
    """Mechanical tags an electrical/BMS row is about."""
    written = _tag(record)
    if written:
        found = []
        for one in catalog.expand_tags(written):
            canonical = catalog.canonical_tag(one)
            hit = canonical if canonical in known else _component(canonical, known)
            if hit:
                found.append((hit, hit == canonical))
        if found:
            return found
    cells = re.findall(r'[A-Z]{1,8}[-_ ]?\d{1,4}(?:[-/]\d{1,3})?[A-Z]?(?:[-_][A-Z]{1,4})?', record['text'].upper())
    found = []
    for one in cells:
        canonical = catalog.canonical_tag(one)
        hit = canonical if canonical in known else _component(canonical, known)
        if hit and (hit, False) not in found:
            found.append((hit, False))
    return found


# ---------------------------------------------------------------- comparison

def _sources(field, facts):
    """Values per source; a source is one file sheet. Repeated quantities in one sheet add up."""
    grouped = defaultdict(list)
    for fact in facts:
        grouped[(fact['file'], fact['sheet'])].append(fact)
    result = []
    for (file, sheet), group in grouped.items():
        options = list(group)
        numbers = [catalog.number(f['value']) for f in group]
        units = {catalog.unit_key(f['unit'] or n[1]) for f, n in zip(group, numbers)}
        if len(group) > 1 and all(n[0] is not None for n in numbers) and len(units) == 1:
            total = sum(n[0] for n in numbers)
            combined = {**group[0], 'value': int(total) if float(total).is_integer() else total, 'unit': group[0]['unit'] or numbers[0][1],
                        'summed': len(group)}
            if field == 'quantity':
                options = [combined]
            elif field in ('motor_power', 'power_input', 'current') and group[0]['role'] == 'electrical':
                options = group + [combined]
        result.append({'file': file, 'sheet': sheet, 'role': group[0]['role'], 'options': options})
    result.sort(key=lambda s: PREFERENCE.get(s['role'], 9))
    return result


def compare_field(field, facts):
    """('same'|'differ'|'incomparable', preferred fact, sources)."""
    sources = _sources(field, [f for f in facts if f['relation'] == 'supported'])
    if not sources:
        return 'same', None, []
    verdicts = set()
    for index, left in enumerate(sources):
        if not any(o.get('summed') for o in left['options']):
            for i, a in enumerate(left['options']):
                verdicts.update(catalog.compare(field, a, b) for b in left['options'][i + 1:])
        for right in sources[index + 1:]:
            pairs = {catalog.compare(field, a, b) for a in left['options'] for b in right['options']}
            verdicts.add('same' if 'same' in pairs else 'differ' if 'differ' in pairs else 'incomparable')
    verdict = 'differ' if 'differ' in verdicts else 'incomparable' if 'incomparable' in verdicts else 'same'
    preferred = next((o for s in sources for o in s['options'] if o['unit'] or not catalog.field_info(field)['dimension']), sources[0]['options'][0])
    if field == 'quantity':
        preferred = next((o for s in sources for o in s['options'] if o['unit']), sources[0]['options'][-1])
    return verdict, preferred, sources


def show(value, unit=None):
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value) + (' ' + str(unit) if unit else '')


def _item(cfg, identity, signature, records, interface, decisions, candidates, options):
    ident = decisions.get(identity, {})
    ranked = []
    for record in records:
        found, why = row_category(record['data']['fields'], record['data'].get('context', {}))
        ranked.append(({'own': 3, 'tag': 2, None: 0}.get(why, 1), -PREFERENCE.get(record['role'], 9), found))
    best = max(ranked, key=lambda r: (r[2] not in ('other', 'non_mechanical'), r[0], r[1]))
    category = best[2]
    override = ident.get('category')
    if override:
        category = override['value']
    facts = [_fact(r, f, v, r['role']) for r in records for f, v in r['data']['fields'].items()]
    for fact in facts:
        if fact['field'] == 'capacity':
            fact['field'] = catalog.settle_capacity(category, fact['unit'] or catalog.number(fact['value'])[1])
    own = {f['field'] for f in facts}
    for record, exact in interface:
        for field, data in record['data']['fields'].items():
            if field not in INTERFACE or (field == 'quantity' and not exact):
                continue
            twin = {'motor_power': 'power_input', 'power_input': 'motor_power'}.get(field)
            facts.append(_fact(record, twin if twin in own and field not in own else field, data, record['role']))
    facts += candidates
    byfield = defaultdict(list)
    for fact in facts:
        byfield[fact['field']].append(fact)
    tags = list(dict.fromkeys(_tag(r) for r in sorted(records, key=lambda r: PREFERENCE.get(r['role'], 9)) if _tag(r)))
    texts = [(PREFERENCE.get(r['role'], 9), r['data'].get('context', {}).get('full_description') or _get(r, 'description')) for r in records]
    descriptions = [t for _, t in sorted(texts, key=lambda t: t[0]) if t]
    contexts = [r['data'].get('context', {}) for r in sorted(records, key=lambda r: PREFERENCE.get(r['role'], 9))]
    above = next((c['parent'] for r, c in zip(sorted(records, key=lambda r: PREFERENCE.get(r['role'], 9)), contexts)
                  if c.get('parent') and not catalog.standalone(_get(r, 'description'))), None)
    entry = catalog.category(category)
    findings, values, log = [], {}, []
    known = catalog.load()['fields']

    def finding(field, kind, message, blocking, relevant=()):
        findings.append({'field': field, 'label': catalog.field_info(field)['label'], 'kind': kind, 'message': message, 'blocking': blocking, 'status': 'Pending',
                         'values': [{'value': show(f['value'], f['unit'] if not isinstance(f['value'], str) or not catalog.number(f['value'])[1] else None),
                                     'place': f['place'], 'role': f['role'], 'file': f['file'], 'link_id': f['link_id']} for f in relevant]})
    valid = {}
    for field, event in ident.items():
        if field in ('category', 'item'):
            log.append({**event, 'validity': 'Current'})
            continue
        current = event['basis'] == field_basis(facts, field)
        log.append({**event, 'validity': 'Current' if current else 'Requires Revalidation'})
        if not current:
            finding(field, 'stale', 'The sources changed after your decision on this field; decide again.', True, byfield.get(field, ()))
        valid[field] = event if current else None
    for field, event in valid.items():
        if event and event['disposition'] == 'unit':
            for fact in byfield[field]:
                if field == 'quantity' or not fact['unit'] and not catalog.number(fact['value'])[1]:
                    fact['written_unit'] = fact['unit']
                    fact['unit'] = event['unit']
                    fact['unit_by_user'] = True
    required = ['quantity'] + entry['key_fields']
    for field in [f for f in byfield if f in known and f not in DESCRIPTIVE] + [f for f in required if f not in byfield]:
        event = valid.get(field)
        supported = byfield.get(field, [])
        settled = event and event['disposition'] in SETTLED
        if settled:
            if event['disposition'] == 'select_source':
                values[field] = {'value': event['source']['value'], 'unit': event['source']['unit'], 'state': 'decision', 'from': event['source']['file']}
            elif event['disposition'] == 'user_value':
                values[field] = {'value': event['value'], 'unit': event.get('unit'), 'state': 'user'}
            else:
                values[field] = {'value': None, 'unit': None, 'state': event['disposition']}
            continue
        if event and event['disposition'] == 'leave_unresolved':
            finding(field, 'unresolved', 'You chose to leave this open.', True, supported)
            values[field] = {'value': None, 'unit': None, 'state': 'pending'}
            continue
        verdict, preferred, sources = compare_field(field, supported)
        if preferred is None:
            if field in required and not (field == 'cooling_capacity' and 'nominal_hp' in byfield):
                finding(field, 'missing', 'Not written in any file read.', True)
            if [f for f in supported if f['relation'] == 'candidate']:
                finding(field, 'check', 'Interpreted value; choose it to use it.', False, supported)
            values[field] = {'value': None, 'unit': None, 'state': 'missing'}
            continue
        if any(f['field'] == field and f['kind'] == 'stale' for f in findings):
            values[field] = {'value': None, 'unit': None, 'state': 'pending'}
            continue
        relevant = [o for s in sources for o in s['options']]
        if verdict == 'differ' and field in SOFT:
            finding(field, 'difference', 'Worded differently in different files.', False, relevant)
        elif verdict == 'differ':
            finding(field, 'conflict', 'Files disagree: ' + ' / '.join(dict.fromkeys(show(f['value'], f['unit'] or catalog.field_info(field)['unit']) for f in relevant)), True, relevant)
            values[field] = {'value': None, 'unit': None, 'state': 'pending'}
            continue
        elif verdict == 'incomparable':
            finding(field, 'check', 'Written in units that cannot be compared safely.', field in required, relevant)
            if field in required:
                values[field] = {'value': None, 'unit': None, 'state': 'pending'}
                continue
        amount, inline = catalog.number(preferred['value'])
        unit = preferred['unit'] or inline
        values[field] = {'value': amount if amount is not None and inline else preferred['value'], 'unit': unit, 'state': 'source', 'from': preferred['place'],
                         'derived': bool(preferred.get('derived_from'))}
        if isinstance(values[field]['value'], str) and amount is not None:
            values[field]['value'] = int(amount) if amount.is_integer() else amount
        if amount is not None and not unit and field in entry['columns'] and catalog.field_info(field)['dimension'] and field not in UNIT_OPTIONAL:
            finding(field, 'unit', 'The unit is not written.', field in required, relevant)
        if field == 'quantity' and not unit and entry['kind'] == 'material':
            finding(field, 'unit', 'The unit of this quantity is not written.', True, relevant)
        if field == 'quantity' and category in ('pipe', 'duct') and (catalog.base_value('quantity', 1, unit) or ('',))[0] == 'count' and not any(f.get('unit_by_user') for f in supported):
            finding(field, 'unit', 'Written in "' + str(unit) + '"; ' + entry['name'].lower() + ' are normally measured by length. Confirm the unit.', True, relevant)
        if [f for f in supported if f['relation'] == 'candidate']:
            finding(field, 'check', 'An interpreted value also exists; choose it to use it.', False, supported)
    notes = sorted({n for r in records for n in r['issues']})
    if 'TAG_RANGE_QUANTITY_MISMATCH' in notes:
        findings[:] = [f for f in findings if not (f['field'] == 'quantity' and f['kind'] == 'missing')]
        finding('quantity', 'missing', 'The written quantity does not match its tag range.', True)
    return {'id': identity, 'ref': identity[:8], 'category': category, 'tag': tags[0] if tags else None, 'other_tags': tags[1:],
            'description': descriptions[0] if descriptions else (entry['name'] if category != 'other' else tags[0] if tags else ''),
            'group': above, 'spec_refs': sorted({c['spec_ref'] for c in contexts if c.get('spec_ref')}),
            'location': next((str(f['value']) for name in ('location', 'floor', 'building') for f in byfield.get(name, ())), None),
            'facts': facts, 'values': values, 'findings': findings, 'decisions': log, 'roles': sorted({r['role'] for r in records}),
            'files': sorted({r['state']['file'] for r in records}), 'interface_files': sorted({r['state']['file'] for r, _ in interface}),
            'record_ids': sorted({r['id'] for r in records}), 'quantity_checks': [],
            'excluded': 'Excluded by your decision' if ident.get('item', {}).get('disposition') == 'exclude' else None}


# ---------------------------------------------------------------- project view

def _amount(item):
    value = item['values'].get('quantity', {})
    return catalog.number(value.get('value'))[0] if value.get('state') in ('source', 'decision', 'user') else None


def _quantity_basis(cfg, view, decisions):
    """BOQ lines without tags and tagged schedule units may be the same machines counted twice."""
    for category in sorted({i['category'] for i in view['items']}):
        if catalog.category(category)['kind'] != 'equipment' or category == 'other':
            continue
        group = [i for i in view['items'] if i['category'] == category]
        tagged = [i for i in group if i['tag']]
        lines = [i for i in group if not i['tag'] and 'boq' in i['roles']]
        listed = {f for i in lines for f in i['files']}
        if not tagged or not lines or all(listed & set(i['files']) for i in tagged):
            continue
        totals = [sum(a for a in amounts if a is not None) if all(a is not None for a in amounts) else None
                  for amounts in ([_amount(i) for i in tagged], [_amount(i) for i in lines])]
        basis = key(totals)
        event = decisions.get((category, 'quantity_basis'))
        choice = event['value'] if event and event['basis'] == basis else None
        name = catalog.category(category)['name']
        if choice is None and totals[0] is not None and totals[0] == totals[1]:
            choice = 'schedule'
            view['checks'].append(_check('same_total', 'info', category, name + ': BOQ lines and the tagged schedule both total ' + show(totals[0]) +
                                         '; the tagged schedule was used once.'))
        if choice == 'schedule':
            for item in lines:
                item['excluded'] = 'Same units as the tagged schedule'
        elif choice == 'boq':
            for item in tagged:
                if 'boq' not in item['roles']:
                    item['excluded'] = 'Same units as the BOQ lines'
        elif choice != 'both':
            view['checks'].append({**_check('double_count', 'blocking', category, name + ': the BOQ lists ' + (show(totals[1]) if totals[1] is not None else 'some') +
                                            ' units without tags and the schedule lists ' + (show(totals[0]) if totals[0] is not None else 'some') +
                                            ' tagged units. Are they the same machines?'), 'field': 'quantity_basis', 'basis': basis})


def _check(kind, severity, category, message, tags=()):
    return {'id': key([kind, category, message])[:10], 'kind': kind, 'severity': severity, 'category': category, 'message': message, 'tags': list(tags)}


def _cross_checks(view, unmatched, drawing_tags, roles):
    items = view['items']
    checks = view['checks']
    by_category = defaultdict(list)
    for item in items:
        if item['tag'] and catalog.category(item['category'])['kind'] == 'equipment':
            by_category[item['category']].append(item)
    for category, group in by_category.items():
        name = catalog.category(category)['name']
        in_boq = [i for i in group if 'boq' in i['roles']]
        in_schedule = [i for i in group if 'schedule' in i['roles']]
        if in_boq and in_schedule:
            only = [i['tag'] for i in in_schedule if 'boq' not in i['roles']]
            if only:
                checks.append(_check('not_in_boq', 'review', category, f'{name}: {len(only)} tag(s) in the schedule are not in the BOQ', only))
            only = [i['tag'] for i in in_boq if 'schedule' not in i['roles']]
            if only:
                checks.append(_check('not_in_schedule', 'review', category, f'{name}: {len(only)} tag(s) in the BOQ are not in the schedule', only))
        if 'electrical' in roles and (catalog.category(category)['motor'] or catalog.category(category)['cooling']):
            missing = [i['tag'] for i in group if not i['interface_files']]
            if missing:
                checks.append(_check('not_in_electrical', 'review', category, f'{name}: {len(missing)} tag(s) were not found in the electrical files', missing))
        if drawing_tags:
            missing = [i['tag'] for i in group if catalog.canonical_tag(i['tag']) not in drawing_tags]
            if missing and len(missing) < len(group):
                checks.append(_check('not_on_drawings', 'review', category, f'{name}: {len(missing)} tag(s) were not found in the drawing text', missing))
    if drawing_tags:
        known = {catalog.canonical_tag(t) for i in items + view['excluded'] for t in [i['tag']] + i.get('other_tags', []) if t}
        extra = sorted(written for tag, written in drawing_tags.items() if tag not in known)
        if extra:
            checks.append(_check('drawing_only', 'review', None, f'{len(extra)} equipment tag(s) appear on drawings but in no BOQ or schedule', extra))
    if unmatched:
        checks.append(_check('interface_only', 'review', None, f'{len(unmatched)} electrical/BMS row(s) name mechanical equipment that is in no BOQ or schedule', unmatched))


def _duplicate_files(view):
    """Two revisions of one BOQ in the same folder would double every quantity."""
    rows = defaultdict(set)
    for item in view['items']:
        if not item['tag']:
            for fact in item['facts']:
                if fact['field'] == 'description' and fact['role'] in ('boq', 'unclassified'):
                    rows[fact['file']].add((_plain(item['description']), item['category']))
    names = sorted(rows)
    for index, left in enumerate(names):
        for right in names[index + 1:]:
            small = min(len(rows[left]), len(rows[right]))
            if small >= 4 and len(rows[left] & rows[right]) >= .6 * small:
                view['checks'].append(_check('duplicate_files', 'blocking', None,
                                             f'"{left}" and "{right}" list mostly the same items. If one is an old revision, exclude it; otherwise quantities are doubled.'))


def project(conn, cfg, states, options=None, scope=None, item_ids=None, quantity_checks=()):
    options, scope = options or {}, dict(scope or {})
    dropped = {f.casefold() for f in options.get('exclude_files', [])}
    states = [s for s in states if s['file'].casefold() not in dropped]
    records = load(conn, states)
    for record in records:
        record['role'] = record['data'].get('role') or record['state']['role']
    rows = [r for r in records if r['kind'] == 'procurement_row']
    purchase = [r for r in rows if r['role'] not in ('electrical', 'bms')]
    interface = [r for r in rows if r['role'] in ('electrical', 'bms')]
    # Decisions: the newest event per item and field wins.
    decisions, category_decisions = defaultdict(dict), {}
    for event in history(conn, cfg, DECISION):
        common = {k: event.get(k) for k in ('field', 'disposition', 'value', 'unit', 'source', 'statement', 'actor', 'created_at')}
        if event.get('category'):
            category_decisions[(event['category'], event['field'])] = {**common, 'basis': event.get('basis')}
        for target in event.get('targets', []):
            decisions[target['item_id']][event['field']] = {**common, 'basis': target['basis']}
            if event['field'] == 'item' and event['disposition'] == 'include':
                decisions[target['item_id']].pop('item')
    groups, seen = defaultdict(list), {}
    split = defaultdict(lambda: defaultdict(set))
    fields = options.get('identity_fields', ['building'])
    for record in purchase:
        if _tag(record):
            for field in fields:
                split[catalog.canonical_tag(_tag(record))][field].add(_plain(_get(record, field)))
    signatures = {}
    for record in purchase:
        tag = _tag(record)
        if tag:
            canonical = catalog.canonical_tag(tag)
            extra = [[f, _plain(_get(record, f))] for f in fields if len(split[canonical][f]) > 1 and '' not in split[canonical][f]]
            signature = ['tag', canonical] + extra
        else:
            signature = _untagged(record, seen)
        identity = key([cfg['project_id'], signature])
        signatures[identity] = signature
        groups[identity].append(record)
    known = defaultdict(list)
    for identity, signature in signatures.items():
        if signature[0] == 'tag':
            known[signature[1]].append(identity)
    linked, unmatched = defaultdict(list), []
    for record in interface:
        targets = _interface_targets(record, known)
        for tag, exact in targets:
            if len(known[tag]) == 1:
                linked[known[tag][0]].append((record, exact))
        about = catalog.category(row_category(record['data']['fields'], {})[0])
        if not targets and (about['motor'] or about['cooling']) and not INTERFACE_NOISE.search(str(_get(record, 'description') or '')):
            unmatched.append((_tag(record) or str(_get(record, 'description') or ''))[:60] + ' (' + place(record) + ')')
    by_id = {r['id']: r for r in records}
    candidates = defaultdict(list)
    for event in history(conn, cfg, ASSOCIATION) + history(conn, cfg, INTERPRETATION):
        for identity in event.get('record_ids') or [event.get('record_id')]:
            record = by_id.get(identity)
            if record and record['data'].get('fields'):
                for field, data in record['data']['fields'].items():
                    if event.get('field') in (None, field):
                        candidates[event['item_id']].append(_fact(record, field, data, record['role'], 'candidate'))
    view = {'schema_version': 'mep-procurement-view/2', 'project_id': cfg['project_id'], 'project_name': cfg['project_name'], 'items': [], 'excluded': [],
            'non_mechanical': [], 'checks': [], 'scope': scope, 'quantity_checks': list(quantity_checks),
            'options': {k: options[k] for k in ('exclude_files',) if options.get(k)}}
    for position, (identity, group) in enumerate(groups.items()):
        item = _item(cfg, identity, signatures[identity], group, linked[identity], decisions, candidates[identity], options)
        item['order'] = position  # As written in the files.
        for check in quantity_checks:
            if set(check['evidence_record_ids']) & set(item['record_ids']):
                item['quantity_checks'].append(check)
                if check['status'] != 'close_within_review_tolerance':
                    settled = item['values'].get('quantity', {}).get('state') in ('decision', 'user')
                    item['findings'].append({'field': 'quantity', 'label': 'Drawing check', 'kind': 'drawing_check', 'blocking': True,
                                             'status': 'Settled' if settled else 'Pending', 'values': [],
                                             'message': 'Drawing measurement: ' + check['status'].replace('_', ' ')})
        view['items'].append(item)
    _quantity_basis(cfg, view, category_decisions)
    view['non_mechanical'] = [{'description': i['description'], 'files': i['files']} for i in view['items'] if i['category'] == 'non_mechanical']
    view['excluded'] = [i for i in view['items'] if i['excluded']]
    view['items'] = [i for i in view['items'] if not i['excluded'] and i['category'] != 'non_mechanical']
    drawing = {catalog.canonical_tag(r['data']['tag']): r['data']['tag'] for r in records if r['kind'] == 'drawing_tag' and r['role'] == 'drawing'}
    _cross_checks(view, unmatched, drawing, {s['role'] for s in states if s['status'] == 'STORED'} | {r['role'] for r in rows})
    _duplicate_files(view)
    accepted = set(options.get('accepted_checks', []))
    view['checks'] = [c for c in view['checks'] if c['id'] not in accepted]
    if item_ids is not None:
        wanted = set(item_ids)
        missing = wanted - {i['id'] for i in view['items']}
        if missing:
            raise ValueError('Requested items are not active in this project: ' + ', '.join(sorted(missing)))
        view['items'] = [i for i in view['items'] if i['id'] in wanted]
    categories = catalog.expand_scope(scope.get('categories'))
    if categories:
        view['items'] = [i for i in view['items'] if i['category'] in categories]
    if scope.get('tags'):
        wanted = {catalog.canonical_tag(t) for t in scope['tags']}
        view['items'] = [i for i in view['items'] if i['tag'] and catalog.canonical_tag(i['tag']) in wanted]
    if scope.get('system'):
        view['items'] = [i for i in view['items'] if any(f['field'] == 'service' and _plain(f['value']) == _plain(scope['system']) for f in i['facts'])]
    active = {i['category'] for i in view['items']}
    if categories or scope.get('tags') or scope.get('system') or item_ids is not None:
        view['checks'] = [c for c in view['checks'] if c['category'] in active or (c['category'] is None and c['severity'] == 'blocking')]
    order = {c['id']: n for n, c in enumerate(catalog.load()['categories'])}
    view['items'].sort(key=lambda i: (order.get(i['category'], 999), re.sub(r'\d+', lambda m: m.group().zfill(6), i['tag'] or '~'), i['order']))
    # Specifications: whole sections per category.
    clauses = [{'record_id': r['id'], 'file': r['state']['file'], 'section': r['source'].get('spec_section'), 'section_title': r['data'].get('section_title'),
                'part': r['data'].get('part'), 'article': r['data'].get('article'), 'article_title': r['data'].get('article_title'),
                'clause': r['source'].get('clause'), 'page': r['source'].get('pdf_page'), 'order': r['data'].get('order', 0), 'text': r['text'],
                'path': r['state']['path'], 'sha256': r['state']['source_sha'], 'archive_path': r['state'].get('archive_path')}
               for r in records if r['kind'] == 'specification']
    choices = history(conn, cfg, SPEC_CHOICE)
    for rule in options.get('specification_rules', []):
        for pattern in rule['requirements'].get('sections', []):
            for clause in clauses:
                if re.search(pattern, clause['section'] or clause['section_title'] or ''):
                    choices += [{'category': c, 'decision': 'include', 'file': clause['file'], 'section': clause['section'] or clause['section_title']}
                                for c in rule['items'].get('categories', [None])]
    choices = list({encoded({k: v for k, v in c.items() if k not in ('created_at',)}): c for c in choices}.values())
    view['specifications'] = {}
    for c in sorted(active, key=lambda c: order.get(c, 999)):
        group = [i for i in view['items'] if i['category'] == c]
        view['specifications'][c] = spec_sections.select(clauses, c, choices, {r for i in group for r in i['spec_refs']},
                                                         spec_sections.wanted_disciplines(c, {f for i in group for f in i['files']}))
    used = defaultdict(set)
    for category, chosen in view['specifications'].items():
        for clause in chosen:
            used[spec_sections.section_key(clause)].add(category)
    sections = {}
    for clause in clauses:
        entry = sections.setdefault(spec_sections.section_key(clause), {'file': clause['file'], 'section': clause['section'], 'title': clause['section_title'],
                                                                         'page': clause['page'], 'clauses': 0})
        entry['clauses'] += 1
    view['sections'] = [{**v, 'categories': sorted(used.get(k, ()))} for k, v in sections.items()]
    for category in view['specifications']:
        primary = [c for c in view['specifications'][category] if c['basis'] != 'general']
        waived = category_decisions.get((category, 'specifications'), {}).get('disposition') == 'not_required'
        if not primary and not waived:
            view['checks'].append({**_check('no_specification', 'blocking' if catalog.category(category)['kind'] == 'equipment' and category != 'other' else 'review', category,
                                            catalog.category(category)['name'] + ': no specification section was found for this category.'), 'field': 'specifications'})
    if not (categories or scope.get('tags') or scope.get('system') or item_ids is not None):
        told = {spec_sections.discipline(s['file'], s['title']) for s in view['sections'] if s['clauses'] >= 5} - {None, 'electrical'}
        have = {spec_sections._GROUPS.get(catalog.category(i['category'])['group']) for i in view['items']} | {spec_sections.discipline(f) for i in view['items'] for f in i['files']}
        for name in sorted(told - have):
            view['checks'].append(_check('specification_only', 'review', None, {'hvac': 'HVAC'}.get(name, name.replace('_', ' ').capitalize()) +
                                         ': specifications were found, but no BOQ or equipment schedule that could be read. The equipment list may be in DWG drawings, or missing.'))
    view['coverage'] = [{'file': s['file'], 'role': s['role'], 'status': s['status'], 'parts': s.get('coverage', []), 'gaps': s.get('gaps', [])} for s in states]
    provided = {s['role'] for s in states if s['status'] == 'STORED'} | {r['role'] for r in rows}
    view['not_provided'] = [r for r in ('boq', 'schedule', 'drawing', 'specification', 'electrical', 'bms') if r not in provided]
    view['fingerprint'] = key(_essence(view))
    return view


def _essence(view, category=None):
    """Everything a reader would see; used for fingerprints."""
    items = [i for i in view['items'] if category in (None, i['category'])]
    return [view['project_id'], view['project_name'],
            [[i['id'], i['category'], i['tag'], i['group'], i['description'], i['location'], i['values'], [[f['field'], f['kind'], f['message'], f['status']] for f in i['findings']],
              sorted([f['field'], str(f['value']), str(f['unit']), f['file']] for f in i['facts'])] for i in items],
            {c: [[x['section'], x['clause'], x['text'], x['page'], x['file']] for x in chosen] for c, chosen in view['specifications'].items() if category in (None, c)},
            [c for c in view['checks'] if category is None or c['category'] == category]]


def category_fingerprint(view, category):
    return key(_essence(view, category))


def issue_blockers(view):
    """What still needs an answer before the selected items go to a supplier."""
    blockers = []
    if not view.get('configuration_current', True):
        blockers.append({'item': None, 'field': 'configuration', 'reason': 'Options changed; run procurement again first.'})
    for check in view['checks']:
        if check['severity'] == 'blocking':
            blockers.append({'item': None, 'category': check['category'], 'field': check.get('field', check['kind']), 'check': check['id'], 'reason': check['message']})
    for item in view['items']:
        for finding in item['findings']:
            if finding['blocking'] and finding['status'] == 'Pending':
                blockers.append({'item': item['tag'] or item['ref'], 'category': item['category'], 'field': finding['field'], 'kind': finding['kind'],
                                 'reason': finding['label'] + ': ' + finding['message']})
    return blockers
