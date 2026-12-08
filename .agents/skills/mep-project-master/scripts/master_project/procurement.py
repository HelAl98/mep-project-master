"""Mechanical procurement within the existing Master: read once, store, compare, decide, deliver.

Registry and ETL own source bytes and evidence; this module only adds run state,
decisions and deliveries to the same project database.
"""
import json
from pathlib import Path
import sqlite3
import sys

from .common import HOME, encoded, key, now, read, resolve, sha, write
from .memory import Memory, connect, project_lock
from .source_currency import load_config, stable_hash
from .procurement_evidence import helper, package_for, role_for
from . import catalog, procurement_items as items, spec_sections, tables

ACTION = 'mechanical_procurement_work_v2'
# The registry only needs title-block information; full reading happens once, here.
REGISTRY_LIMITS = {'extraction_limits': {'max_pdf_pages': 3, 'small_pdf_max_bytes': 1, 'max_rows_per_sheet': 60}}

def _main(executor_role):
    if executor_role!='main':raise PermissionError('Only the Main Agent may write procurement state')

def _registry(skills):
    scripts=str(Path(skills)/'mep-document-registry/scripts')
    if scripts not in sys.path:sys.path.insert(0,scripts)
    from mep_registry.scan import scan_project, choose_database
    return scan_project,choose_database

def prepare(root=None,*,config_path=None,state=None):
    """Resolve one existing project DB, or explicit native initialization paths."""
    root=Path(root or Path.cwd()).resolve(strict=True)
    if not root.is_dir():raise ValueError('Project root must be a directory')
    if config_path:
        cfg=load_config(config_path)
        for name in ('skills_root','registry_config','matching_config','review_config','package_config','quality_config'):
            if cfg.get(name):cfg[name]=str(resolve(Path(cfg['config_path']).parent,cfg[name]))
        return cfg
    state=Path(state).resolve() if state else root.parent/(root.name+'-mep')
    candidates=[root/'rules/master.json',state/'rules/master.json']
    existing=[p for p in candidates if p.is_file()]
    if len(existing)>1:
        configs=[load_config(p) for p in existing]
        if len({c['database'] for c in configs})>1:raise ValueError('Multiple project configurations; Main must resolve the intended existing DB')
    if existing:return load_config(existing[0])
    if state.is_relative_to(root):raise ValueError('Keep new state/output outside original sources')
    _,choose=_registry(HOME.parent)
    found=choose(root)
    db=found if found.is_file() else state/'state/engineering.sqlite'
    pid='mechanical-'+key(str(root))[:16]
    if db.is_file():
        from contextlib import closing
        with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as conn:
            projects=conn.execute('SELECT id,root_path FROM registry_projects').fetchall()
        matching=[p[0] for p in projects if Path(p[1]).resolve()==root]
        if len(matching)!=1:raise ValueError('Existing DB has no unique project for this root; do not create a competing database')
        pid=matching[0]
    cfg=read(HOME/'assets/config/project.example.json')
    cfg.update(project_id=pid,project_name=root.name,source_directory=str(root),database=str(db),
               output_directory=str(state/'outputs'),skills_root=str(HOME.parent))
    cfg['procurement']={'scope':{},'mappings':{},'automatic_until_human_decision':True}
    cfgpath=state/'rules/master.json';write(cfgpath,cfg);cfg['config_path']=str(cfgpath)
    return cfg


# ---------------------------------------------------------------- state

def _options(conn, cfg):
    options = dict(cfg.get('procurement', {}))
    if not options.get('scope'):
        parent = cfg.get('scope', {})
        options['scope'] = {k: v for k, v in {'system': parent.get('system'), 'categories': parent.get('categories')}.items() if v}
    for event in items.history(conn, cfg, 'procurement_options_v1'):
        options.update(event['options'])
    return options


NOT_DOCUMENTS = {'.log', '.bak', '.ctb', '.stb', '.pc3', '.shx', '.tmp', '.sv$', '.dwl', '.dwl2', '.err', '.lnk', '.ini'}


def _options_basis(options):
    return key({k: v for k, v in options.items() if k in ('mappings', 'roles', 'quantity_checks', 'quantity_tolerances')})


def _last_run(conn, cfg):
    runs = items.history(conn, cfg, ACTION)
    return runs[-1] if runs else {}


def _last_state(conn, cfg):
    """Source states of the last run, with interpreted records attached to their document."""
    states = []
    for reference in _last_run(conn, cfg).get('sources', []):
        if isinstance(reference, dict):
            states.append(reference)
            continue
        row = conn.execute('SELECT payload_json FROM master_procurement_sources WHERE id=?', (reference,)).fetchone()
        if row:
            states.append(json.loads(row[0]))
    for interpretation in items.history(conn, cfg, items.INTERPRETATION):
        for source in states:
            if interpretation['original_record_id'] in source['record_ids'] and interpretation['source_sha'] == source['source_sha']:
                source['record_ids'] = list(dict.fromkeys(source['record_ids'] + interpretation['record_ids']))
    return states


def _snapshot(conn, cfg, scope=None, item_ids=None):
    options, last = _options(conn, cfg), _last_run(conn, cfg)
    if not last:
        raise ValueError('This project has not been read yet with this version. Run "procurement run" first.')
    view = items.project(conn, cfg, _last_state(conn, cfg), options, scope if scope is not None else options.get('scope'), item_ids, last.get('quantity_checks', []))
    view['configuration_current'] = last.get('options_basis') == _options_basis(options)
    return view


def snapshot(cfg, *, scope=None, item_ids=None):
    conn = connect(cfg)
    try:
        return _snapshot(conn, cfg, scope, item_ids)
    finally:
        conn.close()


def _verify(entries):
    """Cited originals and their archived copies must still be the bytes that were read."""
    done = set()
    for entry in entries:
        for field in ('path', 'archive_path'):
            if entry.get(field) and (entry[field], entry['sha256']) not in done:
                done.add((entry[field], entry['sha256']))
                if stable_hash(entry[field]).get('sha256') != entry['sha256']:
                    raise ValueError('Source evidence requires revalidation; the file changed or is missing. Run again: ' + Path(entry['path']).name)


# ---------------------------------------------------------------- run

def run_procurement(cfg, *, scope=None, options=None, executor_role='main'):
    _main(executor_role)
    root = Path(cfg['source_directory']).resolve(strict=True)
    out = Path(cfg['output_directory']).resolve()
    if out.is_relative_to(root) or out == root or out in root.parents:
        raise ValueError('Output must be separate from original sources')
    if scope:
        catalog.expand_scope(scope.get('categories'))
    with project_lock(cfg):
        scan, _ = _registry(cfg['skills_root'])
        inventory = scan(root, cfg['database'], cfg['project_id'], read(cfg['registry_config']) if cfg.get('registry_config') else REGISTRY_LIMITS, cfg['skills_root'])
        memory = Memory(cfg, writable=True)
        conn = memory.conn
        items.schema(conn)
        store = helper(cfg['skills_root'], 'etl-pipeline', 'mep_store.py').Store(cfg['database'])
        states, processed, reused = [], 0, 0
        try:
            if options is not None:
                from .procurement_rules import validate_options
                validate_options(options)
                items.audit(conn, cfg, 'procurement_options_v1', {'options': options})
                conn.commit()
            opts = _options(conn, cfg)
            here = Path(__file__).parent
            code = key([sha(here / n) for n in ('procurement_evidence.py', 'procurement_geometry.py', 'tables.py', 'spec_sections.py', 'catalog.py')] + [sha(catalog.PATH)])
            from . import office_convert
            office_convert.convert(cfg, [f for f in inventory['files'] if Path(f['relative_path']).suffix.lower() in office_convert.TARGET and f.get('sha256')
                                         and (root / f['relative_path']).is_file() and not f['filename'].startswith('~$')])
            for file in inventory['files']:
                relative = file['relative_path']
                if cfg.get('scope', {}).get('file_ids') and file['file_id'] not in cfg['scope']['file_ids']:
                    continue
                path = root / relative
                if path.name.startswith('~$') or path.name.casefold() in ('thumbs.db', 'desktop.ini', '.ds_store') or path.suffix.lower() in NOT_DOCUMENTS:
                    continue
                role = opts.get('roles', {}).get(relative) or role_for(file)
                mapping = opts.get('mappings', {}).get(relative, {})
                readable = office_convert.location(cfg, file) if path.suffix.lower() in office_convert.TARGET and file.get('sha256') else None
                readable = readable if readable and readable.is_file() else None
                basis = key([file.get('sha256'), mapping, code, role, relative, readable is not None])
                state = {'file_id': file['file_id'], 'file': relative, 'source_sha': file.get('sha256'), 'basis': basis, 'path': str(path), 'role': role,
                         'archive_path': file.get('archive_path'), 'status': 'UNREADABLE', 'record_ids': [], 'gaps': [], 'coverage': []}
                if not path.is_file():
                    states.append({**state, 'status': 'MISSING', 'gaps': [{'code': 'MISSING', 'message': 'This file was read before and is no longer in the folder.'}]})
                    continue
                previous = conn.execute('SELECT id,payload_json FROM master_procurement_sources WHERE project_id=? AND file_id=? AND basis=? ORDER BY rowid DESC LIMIT 1',
                                        (cfg['project_id'], file['file_id'], basis)).fetchone()
                old = json.loads(previous['payload_json']) if previous else None
                # Unchanged bytes and code are never read twice; only access failures are retried.
                if old and (old['status'] == 'UNREADABLE' and all(g.get('error_type') in (None, 'BadZipFile', 'UnicodeDecodeError', 'ValueError') for g in old['gaps']) or
                            old['status'] == 'STORED' and stable_hash(file['archive_path']).get('sha256') == file['sha256']):
                    states.append({**old, 'id': previous['id']})
                    reused += 1
                    continue
                try:
                    package, gap = package_for(file, path, cfg['skills_root'], mapping, role, readable)
                    if gap:
                        state['gaps'].append(gap)
                    else:
                        state['coverage'] = package.pop('coverage')
                        state['gaps'] += [{**i, 'message': (i['sheet'] + ': ' if i.get('sheet') else '') + i['message']} for i in package['issues']]
                        if package['records']:
                            result = store.ingest(package)
                            state.update(status='STORED', record_ids=result['record_ids'])
                        elif not state['gaps']:
                            state['gaps'].append({'code': 'NO_CONTENT', 'message': 'Nothing readable was found in this file.'})
                        processed += 1
                except ImportError:
                    raise
                except Exception as error:  # One damaged file never stops the others.
                    state['gaps'].append({'code': 'ERROR', 'message': 'Could not be read: ' + str(error)[:300], 'error_type': type(error).__name__})
                state['id'] = key([cfg['project_id'], file['file_id'], basis, state])
                items.insert(conn, 'master_procurement_sources', {'id': state['id'], 'project_id': cfg['project_id'], 'file_id': file['file_id'],
                             'source_sha': file['sha256'], 'basis': basis, 'payload_json': encoded(state), 'created_at': now()})
                conn.commit()
                states.append(state)
            present = {s['file'] for s in states}
            for old in _last_state(conn, cfg):
                if old['file'] not in present and not Path(old['path']).is_file():
                    states.append({**{k: v for k, v in old.items() if k != 'id'}, 'status': 'MISSING', 'record_ids': [], 'coverage': [],
                                   'gaps': [{'code': 'MISSING', 'message': 'This file was read before and is no longer in the folder.'}]})
            from .procurement_geometry import evaluate
            checks = evaluate(conn, cfg, states, opts)
            event = {'sources': [s.get('id') or s for s in states], 'options_basis': _options_basis(opts), 'quantity_checks': checks}
            if _last_run(conn, cfg) != json.loads(encoded(event)):
                items.audit(conn, cfg, ACTION, event)
            conn.commit()
            full = _snapshot(conn, cfg, {})
            wanted = scope if scope is not None else opts.get('scope')
            view = _snapshot(conn, cfg, wanted) if wanted else full
        finally:
            store.close()
            memory.close()
        from .supplier_draft import render_procurement_items
        rendered = render_procurement_items(cfg, view, mode='review', internal=full)
        return {**summary(view, full), 'processed_sources': processed, 'reused_sources': reused, 'deliveries': rendered['deliveries'],
                'internal_review': rendered['internal_review'], 'config': cfg.get('config_path')}


# ---------------------------------------------------------------- what the user sees

def _short(value, size=160):
    value = str(value)
    return value if len(value) <= size else value[:size - 1] + '…'


def summary(view, full=None, limit=12):
    """A short answer for the conversation; the workbook holds the detail."""
    full = full or view
    name = lambda c: catalog.category(c)['name']
    categories, missing, conflicts = {}, {}, []
    for item in view['items']:
        row = categories.setdefault(item['category'], {'category': item['category'], 'name': name(item['category']), 'lines': 0, 'conflicts': 0, 'missing': 0,
                                                       'spec_clauses': len(view['specifications'].get(item['category'], []))})
        row['lines'] += 1
        for finding in item['findings']:
            if finding['status'] != 'Pending':
                continue
            if finding['kind'] in ('conflict', 'drawing_check', 'stale', 'unresolved') or finding['kind'] == 'check' and finding['blocking']:
                row['conflicts'] += 1
                conflicts.append({'item': item['tag'] or item['ref'], 'category': item['category'], 'field': finding['field'], 'problem': _short(finding['message']),
                                  'values': [v['value'] + ' <- ' + v['place'] for v in finding['values'][:4]]})
            elif finding['kind'] in ('missing', 'unit') and finding['blocking']:
                row['missing'] += 1
                entry = missing.setdefault((item['category'], finding['field'], finding['message']),
                                           {'category': item['category'], 'field': finding['field'], 'problem': finding['message'], 'count': 0, 'examples': []})
                entry['count'] += 1
                if len(entry['examples']) < 4:
                    entry['examples'].append(item['tag'] or _short(item['description'], 50))
    not_read, partly, kinds = [], [], {}
    for file in full['coverage']:
        if file['status'] == 'STORED':
            bad = [p['sheet'] for p in file['parts'] if p['status'] in ('not_understood', 'hidden')]
            notes = [g['message'] for g in file['gaps'] if g.get('code') != 'MAPPING_NEEDED']
            if bad or notes:
                partly.append({'file': file['file'], 'parts_not_read': bad[:6], 'notes': [_short(n) for n in notes[:3]]})
        elif any(g.get('code') == 'UNSUPPORTED' for g in file['gaps']):
            kinds.setdefault((Path(file['file']).suffix.lower() or '(none)', file['gaps'][0]['message']), []).append(file['file'])
        else:
            not_read.append({'file': file['file'], 'why': _short('; '.join(g['message'] for g in file['gaps']) or 'Headings not understood', 220)})
    for (suffix, why), files in kinds.items():
        not_read.append({'file': files[0] if len(files) == 1 else f'{len(files)} {suffix} files', 'why': why})
    blockers = items.issue_blockers(view)
    return {'status': 'REVIEW_REQUIRED' if blockers else 'DRAFT_READY', 'project': view['project_name'], 'items': len(view['items']),
            'categories': list(categories.values()), 'conflicts': conflicts[:limit], 'more_conflicts': max(0, len(conflicts) - limit),
            'missing': sorted(missing.values(), key=lambda m: -m['count'])[:limit],
            'checks': [{'id': c['id'], 'must_answer': c['severity'] == 'blocking', 'message': _short(c['message'], 220), 'tags': c['tags'][:8]}
                       for c in sorted(view['checks'], key=lambda c: c['severity'] != 'blocking') if c['severity'] != 'info'][:limit],
            'files_read': sum(f['status'] == 'STORED' for f in full['coverage']), 'files_not_read': not_read[:limit], 'files_partly_read': partly[:limit],
            'not_provided': full['not_provided'], 'left_out': len(full['excluded']), 'not_mechanical': len(full['non_mechanical']),
            'blockers': len(blockers), 'fingerprint': view['fingerprint']}


def brief(result):
    """Run result without what the workbook already holds."""
    made = {d['category']: d for d in result.pop('deliveries')}
    result['packages'] = [f"{c['name']} ({c['category']}): {c['lines']} line(s), {c['conflicts']} conflict(s), {c['missing']} missing, {c['spec_clauses']} spec clause(s) - {made[c['category']]['status']}"
                          for c in result.pop('categories')]
    folders = {str(Path(d['xlsx']).parents[1]) for d in made.values()}
    result['packages_folder'] = folders.pop() if len(folders) == 1 else sorted(folders)
    return {k: v for k, v in result.items() if v not in ([], 0, None) or k in ('items', 'processed_sources', 'blockers')}


def show(cfg, what, *, scope=None, item_ids=None, limit=40):
    """One readable slice of the saved view; never re-reads a document."""
    view = snapshot(cfg, scope=scope, item_ids=item_ids)
    label = lambda i: i['tag'] or i['ref']
    pending = lambda i: [f for f in i['findings'] if f['status'] == 'Pending']
    if what == 'full':
        return view
    if what == 'items':
        rows = [{'item': label(i), 'id': i['ref'], 'category': i['category'], 'description': _short(i['description'], 100),
                 'values': {f: items.show(v['value'], v['unit']) if v['value'] is not None else v['state'].upper() for f, v in i['values'].items()},
                 'findings': [f['field'] + ': ' + _short(f['message'], 120) for f in pending(i) if f['blocking'] or f['kind'] == 'difference']} for i in view['items']]
    elif what == 'sources':
        rows = [{'item': label(i), 'id': i['ref'], 'facts': [{'field': f['field'], 'value': items.show(f['value'], f['unit']), 'where': f['place'], 'source_link': f['link_id']}
                                                             for f in i['facts']]} for i in view['items']]
    elif what == 'conflicts':
        rows = [{'item': label(i), 'id': i['ref'], 'category': i['category'], 'field': f['field'], 'problem': f['message'],
                 'values': [v['value'] + ' <- ' + v['place'] for v in f['values']]}
                for i in view['items'] for f in pending(i) if f['kind'] in ('conflict', 'check', 'difference', 'drawing_check', 'stale', 'unresolved')]
    elif what == 'missing':
        rows = [{'item': label(i), 'id': i['ref'], 'category': i['category'], 'field': f['field'], 'problem': f['message'], 'description': _short(i['description'], 80)}
                for i in view['items'] for f in pending(i) if f['kind'] in ('missing', 'unit')]
    elif what == 'specs':
        rows = []
        for category, chosen in view['specifications'].items():
            grouped = {}
            for clause in chosen:
                entry = grouped.setdefault((clause['file'], clause['section'], clause['section_title']),
                                           {'category': category, 'file': clause['file'], 'section': clause['section'], 'title': clause['section_title'],
                                            'why': clause['basis'], 'clauses': 0, 'first_page': clause['page']})
                entry['clauses'] += 1
            rows += grouped.values()
        rows += [{'category': None, 'file': s['file'], 'section': s['section'], 'title': s['title'], 'why': 'not used', 'clauses': s['clauses'], 'first_page': s['page']}
                 for s in view['sections'] if not s['categories']]
    elif what == 'files':
        rows = view['coverage']
    elif what == 'checks':
        rows = view['checks']
    elif what == 'blockers':
        rows = items.issue_blockers(view)
    else:
        return {**summary(view), 'next': 'Use --show items|conflicts|missing|checks|specs|files|sources|blockers for detail'}
    return {'show': what, 'total': len(rows), 'rows': rows[:limit], 'more': max(0, len(rows) - limit), 'fingerprint': view['fingerprint']}


def find_items(view, names=None, categories=None, tags=None):
    """Items by full ID, unique ID prefix, tag or category."""
    chosen, everything = {}, view['items'] + view['excluded']
    for name in (names or []) + (tags or []):
        hits = [i for i in everything if i['id'] == name]
        if not hits:
            hits = [i for i in everything if i['tag'] and catalog.canonical_tag(name) in {catalog.canonical_tag(t) for t in [i['tag']] + i['other_tags']}]
        if not hits and len(name) >= 6:
            hits = [i for i in everything if i['id'].startswith(name.casefold())]
            if len(hits) > 1:
                raise ValueError('More than one item starts with ' + name)
        if not hits:
            raise ValueError('No item found for "' + name + '"')
        chosen.update({i['id']: i for i in hits})
    wanted = catalog.expand_scope(categories)
    if wanted:
        chosen = {i['id']: i for i in view['items'] if i['category'] in wanted and (not (names or tags) or i['id'] in chosen)}
    return list(chosen.values())


# ---------------------------------------------------------------- decisions

def _human(statement, actor):
    if not isinstance(statement, str) or not statement.strip() or not isinstance(actor, str) or not actor.strip():
        raise ValueError("The user's own words (--statement) and name (--actor) are required")


def decide(cfg, names=None, field=None, *, categories=None, tags=None, source=None, value=None, unit=None, disposition=None,
           statement=None, actor=None, executor_role='main'):
    """Record the user's answer for one field of one item, several items or a whole category."""
    _main(executor_role)
    _human(statement, actor)
    if not field:
        raise ValueError('Which field? For example quantity, cooling_capacity, item, category')
    if disposition is None:
        disposition = 'select_source' if source else 'user_value' if value is not None else 'unit' if unit else None
    allowed = {'item': ('exclude', 'include'), 'category': ('user_value',), 'specifications': ('not_required', 'leave_unresolved'),
               'quantity_basis': ('user_value',)}.get(field, items.DISPOSITIONS)
    if disposition not in allowed:
        raise ValueError('For ' + field + ' choose one of: ' + ', '.join(allowed))
    if disposition == 'user_value' and (value is None or str(value).strip() == ''):
        raise ValueError('Value required')
    if disposition == 'unit' and not unit:
        raise ValueError('Unit required')
    with project_lock(cfg):
        conn = connect(cfg, writable=True)
        try:
            view = _snapshot(conn, cfg, {})
            payload = {'schema_version': 'mep-procurement-decision/2', 'field': field, 'disposition': disposition, 'value': value, 'unit': unit, 'source': None,
                       'targets': [], 'statement': statement, 'actor': actor, 'independently_authenticated': False, 'created_at': now()}
            if field in ('specifications', 'quantity_basis'):
                wanted = catalog.expand_scope(categories)
                if not wanted or len(wanted) != 1:
                    raise ValueError('Name one category')
                payload['category'] = next(iter(wanted))
                if field == 'quantity_basis':
                    if value not in ('schedule', 'boq', 'both'):
                        raise ValueError('quantity_basis is schedule (same machines, use the schedule), boq (same machines, use the BOQ) or both (different machines)')
                    check = next((c for c in view['checks'] if c.get('field') == 'quantity_basis' and c['category'] == payload['category']), None)
                    if not check:
                        raise ValueError('There is no quantity question for this category')
                    payload['basis'] = check['basis']
                items.audit(conn, cfg, items.DECISION, payload, actor, statement)
                conn.commit()
                return {'recorded': True, 'field': field, 'category': payload['category'], 'disposition': disposition, 'value': value}
            if field == 'category':
                chosen = catalog.expand_scope([value])
                if len(chosen) != 1:
                    raise ValueError('Name one exact category')
                payload['value'] = next(iter(chosen))
            targets = find_items(view, names, categories, tags)
            if not targets:
                raise ValueError('Which item? Use --item, --tag or --category')
            if field not in set(catalog.load()['fields']) | {'category', 'item'} and not any(f['field'] == field for i in targets for f in i['facts']):
                raise ValueError('Unknown field "' + field + '"')
            bulk = categories and not names and not tags
            if bulk and disposition in ('user_value', 'supplier_to_propose', 'not_required') and field != 'category':
                # A category-wide answer fills what is open; it never overwrites values the files agree on.
                targets = [i for i in targets if any(f['field'] == field and f['status'] == 'Pending' and f['blocking'] for f in i['findings'])]
                if not targets:
                    raise ValueError('Nothing is open for this field in that category')
            if disposition == 'unit':
                targets = [i for i in targets if any(f['field'] == field and not f['unit'] for f in i['facts']) or
                           any(f['field'] == field and f['kind'] == 'unit' for f in i['findings']) or names and field == 'quantity']
                if not targets:
                    raise ValueError('No value without a unit was found for this field')
            if disposition == 'select_source':
                if len(targets) != 1 and not bulk:
                    raise ValueError('Choosing a source needs one item')
                for item in targets:
                    facts = [f for f in item['facts'] if f['field'] == field]
                    options = [o for s in items.compare_field(field, facts)[2] for o in s['options']] + [f for f in facts if f['relation'] == 'candidate']
                    hits = [o for o in options if o['link_id'] == source] or [o for o in options if source.casefold() in (o['file'] + ' ' + o['place'] + ' ' + o['role']).casefold()]
                    if not hits and bulk:
                        continue
                    if not hits:
                        raise ValueError('That source has no "' + field + '" for this item. Available: ' +
                                         '; '.join(items.show(o['value'], o['unit']) + ' <- ' + o['place'] for o in options))
                    if len({(str(h['value']), h['unit']) for h in hits}) > 1:
                        raise ValueError('That source gives more than one value; state the value itself')
                    _verify([hits[0]])
                    event = {**payload, 'source': {k: hits[0][k] for k in ('file', 'value', 'unit', 'place')},
                             'targets': [{'item_id': item['id'], 'basis': items.field_basis(item['facts'], field)}]}
                    items.audit(conn, cfg, items.DECISION, event, actor, statement)
                    payload['targets'] = payload['targets'] + event['targets']
                if not payload['targets']:
                    raise ValueError('No item in that category has this field in that source')
            else:
                payload['targets'] = [{'item_id': i['id'], 'basis': items.field_basis(i['facts'], field)} for i in targets]
                items.audit(conn, cfg, items.DECISION, payload, actor, statement)
            conn.commit()
            return {'recorded': True, 'field': field, 'disposition': disposition, 'value': payload['value'], 'unit': unit, 'items': len(payload['targets']),
                    'item_ids': [t['item_id'] for t in payload['targets']][:20], 'next': 'Run again to refresh the files'}
        finally:
            conn.close()


def choose_specification(cfg, decision, *, categories=None, section=None, article=None, clause=None, file=None, statement=None, actor=None, executor_role='main'):
    """Accept or reject a section, article or clause for one category or for all."""
    _main(executor_role)
    _human(statement, actor)
    if decision not in ('include', 'exclude'):
        raise ValueError('include or exclude')
    if not (section or article or clause):
        raise ValueError('Name a section, article or clause')
    if clause and not section:
        raise ValueError('Name the section of this clause too')
    with project_lock(cfg):
        conn = connect(cfg, writable=True)
        try:
            choice = {'section': section, 'article': article, 'clause': clause, 'file': file}
            stored = [{'file': r['state']['file'], 'section': r['source'].get('spec_section'), 'section_title': r['data'].get('section_title'),
                       'article': r['data'].get('article'), 'article_title': r['data'].get('article_title'), 'clause': r['source'].get('clause'), 'text': r['text']}
                      for r in items.load(conn, _last_state(conn, cfg)) if r['kind'] == 'specification']
            covered = sum(spec_sections.matches(choice, c) for c in stored)
            if not covered:
                raise ValueError('No such section/article/clause in the specifications that were read')
            wanted = sorted(catalog.expand_scope(categories) or [None], key=str)
            for category in wanted:
                items.audit(conn, cfg, items.SPEC_CHOICE, {**choice, 'category': category, 'decision': decision, 'statement': statement, 'actor': actor,
                                                           'created_at': now()}, actor, statement)
            conn.commit()
            after = _snapshot(conn, cfg, {})
            return {'recorded': True, 'decision': decision, 'choice': {k: v for k, v in choice.items() if v}, 'clauses_covered': covered,
                    'clauses_now': {c: len(v) for c, v in after['specifications'].items() if wanted == [None] or c in wanted}, 'next': 'Run again to refresh the files'}
        finally:
            conn.close()


def link_evidence(cfg, name, record_id, *, field=None, basis, executor_role='main'):
    """Attach a stored record to an item as a candidate value the user may choose."""
    _main(executor_role)
    if not str(basis or '').strip():
        raise ValueError('Association basis is required')
    with project_lock(cfg):
        conn = connect(cfg, writable=True)
        try:
            item = find_items(_snapshot(conn, cfg, {}), [name])[0]
            if record_id not in {r for s in _last_state(conn, cfg) for r in s.get('record_ids', [])}:
                raise ValueError('Association needs current project evidence, not foreign/history data')
            _verify([items.core_fact(conn, record_id)['citation']])
            items.audit(conn, cfg, items.ASSOCIATION, {'item_id': item['id'], 'record_id': record_id, 'field': field, 'basis': basis,
                                                       'engineering_approval_created': False})
            conn.commit()
            return {'recorded': True, 'item_id': item['id']}
        finally:
            conn.close()


def configure(cfg, options, *, executor_role='main'):
    _main(executor_role)
    from .procurement_rules import validate_options
    validate_options(options)
    with project_lock(cfg):
        conn = connect(cfg, writable=True)
        try:
            items.audit(conn, cfg, 'procurement_options_v1', {'options': options})
            conn.commit()
            return {'saved_options': options, 'next': 'Run procurement again'}
        finally:
            conn.close()


def record_reasoning(cfg, receipt, *, executor_role='main'):
    """Audit native-host reasoning/fallback supplied by Main; never dispatch a model."""
    _main(executor_role)
    roles = {'document_extractor', 'specification_analyst', 'cad_analyst', 'equipment_matcher', 'conflict_analyst', 'critical_reviewer'}
    if receipt.get('role') not in roles or not receipt.get('task_id') or not receipt.get('basis'):
        raise ValueError('Bounded configured role, task ID and evidence/question basis required')
    if receipt['role'] == 'critical_reviewer' and not receipt.get('explicit_user_request'):
        raise PermissionError('Critical review requires the actual explicit user request')
    if receipt.get('actual_model') and not receipt.get('runtime_evidence'):
        raise ValueError('A configured model is not verified runtime model evidence')
    if not receipt.get('runtime_evidence') and not receipt.get('fallback_reason'):
        raise ValueError('Record the supported Main fallback instead of inventing a model call')
    with project_lock(cfg):
        conn = connect(cfg, writable=True)
        try:
            active = {r for s in _last_state(conn, cfg) for r in s.get('record_ids', [])}
            if not set(receipt.get('evidence_ids', [])) <= active:
                raise ValueError('Reasoning evidence must be current project records')
            payload = {**receipt, 'engineering_approval_created': False, 'writer': 'Main Agent'}
            items.audit(conn, cfg, 'procurement_reasoning_v1', payload)
            conn.commit()
            return payload
        finally:
            conn.close()


def interpret(cfg, name, record_id, fields, excerpt, basis, *, executor_role='main'):
    """Main's bounded reading of stored text. Every value must literally occur in the cited excerpt."""
    _main(executor_role)
    if not fields or not isinstance(fields, dict) or not excerpt or not basis:
        raise ValueError('Exact fields, excerpt and interpretation basis required')
    import re
    with project_lock(cfg):
        conn = connect(cfg, writable=True)
        try:
            item = find_items(_snapshot(conn, cfg, {}), [name])[0]
            if record_id not in {r for s in _last_state(conn, cfg) for r in s.get('record_ids', [])}:
                raise ValueError('Interpretation needs current stored project evidence')
            source = items.core_fact(conn, record_id)
            if excerpt not in source['record']['raw_text']:
                raise ValueError('Excerpt must be exact original text')
            for field, fact in fields.items():
                if not field or not isinstance(fact, dict) or fact.get('value') in (None, ''):
                    raise ValueError('Interpretation field/value required')
                fact.setdefault('unit', None)
                literal = str(fact['value'])
                boundary = r'[\w.]' if re.match(r'^[+-]?\d', literal) else r'\w'
                if not re.search(r'(?<!' + boundary + ')' + re.escape(literal) + r'(?!' + boundary + ')', excerpt):
                    raise ValueError('Value must preserve its literal source wording')
                if fact.get('unit') and str(fact['unit']) not in excerpt:
                    raise ValueError('Unit must be explicitly present in the cited text')
            _verify([source['citation']])
            record = {'kind': 'procurement_interpretation', 'raw_text': excerpt,
                      'source': {**source['record']['source'], 'method': 'master-procurement-bounded-interpretation/1', 'original_record_id': record_id},
                      'data': {'fields': fields, 'original_record_id': record_id, 'interpretation_basis': basis},
                      'review': {'status': 'unreviewed', 'issues': ['INTERPRETATION_CANDIDATE_NOT_APPROVED']}}
            store = helper(cfg['skills_root'], 'etl-pipeline', 'mep_store.py').Store(cfg['database'])
            try:
                result = store.ingest({'schema_version': 'mep-evidence/1', 'document': json.loads(source['metadata_json']), 'records': [record], 'issues': []})
            finally:
                store.close()
            payload = {'item_id': item['id'], 'original_record_id': record_id, 'source_sha': source['sha256'], 'record_ids': result['record_ids'],
                       'basis': basis, 'engineering_approval_created': False}
            items.audit(conn, cfg, items.INTERPRETATION, payload)
            conn.commit()
            return payload
        finally:
            conn.close()


def confirm_issue(cfg, names=None, fingerprint=None, statement=None, actor=None, *, categories=None, tags=None, exclude=None, executor_role='main'):
    """Write FOR QUOTATION files for exactly what the user reviewed and confirmed. Nothing is sent."""
    _main(executor_role)
    _human(statement, actor)
    with project_lock(cfg):
        conn = connect(cfg, writable=True)
        try:
            base = _snapshot(conn, cfg, {})
            chosen = [i['id'] for i in find_items(base, names, categories, tags) if not i['excluded']]
            if not chosen:
                raise ValueError('Which items? Use --category, --item or --tag')
            view = _snapshot(conn, cfg, {}, chosen)
            if view['fingerprint'] != fingerprint:
                raise ValueError('What you reviewed has changed, or the fingerprint is not for this selection. Current fingerprint: ' + view['fingerprint'])
            dropped = {i['id'] for i in find_items(base, exclude)} if exclude else set()
            if dropped and (not dropped <= set(chosen) or dropped == set(chosen)):
                raise ValueError('Exclusions must leave a nonempty subset of the reviewed scope')
            if dropped:
                view = _snapshot(conn, cfg, {}, [i for i in chosen if i not in dropped])
            blockers = items.issue_blockers(view)
            if blockers:
                raise ValueError('FOR ISSUE blocked; ' + str(len(blockers)) + ' open point(s): ' + encoded(blockers[:10]))
            _verify([f for i in view['items'] for f in i['facts']] + [c for part in view['specifications'].values() for c in part] +
                    [items.core_fact(conn, r)['citation'] for i in view['items'] for c in i['quantity_checks'] for r in c['evidence_record_ids']])
            confirmation = {'item_ids': [i['id'] for i in view['items']], 'fingerprint': view['fingerprint'], 'statement': statement, 'actor': actor,
                            'excluded_item_ids': sorted(dropped), 'reviewed_fingerprint': fingerprint}
            items.audit(conn, cfg, 'procurement_issue_authorization_v1', confirmation, actor, statement)
            conn.commit()
            from .supplier_draft import render_procurement_items
            rendered = render_procurement_items(cfg, view, mode='issue', issue_confirmation=confirmation)
            payload = {'schema_version': 'mep-procurement-issue-confirmation/2', **confirmation, 'deliveries': rendered['deliveries'],
                       'independently_authenticated': False, 'engineering_approval_inferred': False}
            items.audit(conn, cfg, 'procurement_issue_confirmation_v1', payload, actor, statement)
            conn.commit()
            return {'mode': 'issue', 'items': len(payload['item_ids']), 'excluded_item_ids': payload['excluded_item_ids'], 'deliveries': payload['deliveries'], 'sent': False}
        finally:
            conn.close()
