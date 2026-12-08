"""Whole procurement route on small synthetic projects; never a real project approval."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from docx import Document
from openpyxl import Workbook, load_workbook
from reportlab.pdfgen.canvas import Canvas
from master_project import procurement as p
from master_project import procurement_items as items

MASTER = Path(__file__).resolve().parents[1] / 'master.py'
WHO = {'statement': 'SYNTHETIC TEST ANSWER', 'actor': 'Fixture engineer'}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='mep-')
        self.addCleanup(self.tmp.cleanup)
        self.src = Path(self.tmp.name) / 'Tower'
        self.src.mkdir()

    def xlsx(self, name, *rows, **sheets):
        book = Workbook()
        book.active.title = 'Sheet1'
        for row in rows:
            book.active.append(row)
        for title, content in sheets.items():
            page = book.create_sheet(title)
            for row in content:
                page.append(row)
        book.save(self.src / name)

    def pdf(self, name, *pages):
        canvas = Canvas(str(self.src / name))
        for lines in pages:
            for index, line in enumerate(lines):
                canvas.drawString(40, 800 - index * 20, line)
            canvas.showPage()
        canvas.save()

    def run_it(self, **options):
        if not hasattr(self, 'cfg'):
            self.cfg = p.prepare(self.src)
        return p.run_procurement(self.cfg, **options)

    def item(self, tag):
        return next(i for i in p.snapshot(self.cfg)['items'] if i['tag'] == tag)

    def kinds(self, tag):
        return {(f['field'], f['kind']) for f in self.item(tag)['findings']}

    def hvac(self):
        self.xlsx('Equipment Schedule.xlsx', ['Tag', 'Description', 'System', 'Cooling Capacity (TR)', 'Air Flow (l/s)', 'Motor Power (kW)', 'Quantity'],
                  ['AHU-01', 'Air handling unit', 'CHW', 30, 5000, 7.5, 2], ['AHU-02', 'Air handling unit', 'CHW', 20, 4000, 5.5, 1])
        self.xlsx('BOQ HVAC.xlsx', ['Equipment', 'Description', 'Capacity (kW)', 'Qty', 'Unit', 'Rate'],
                  ['AHU 1', 'Air handling unit', 105.5, 3, 'no', 9999], ['AHU 2', 'Air handling unit', 90, 1, 'no', 8888])
        self.xlsx('Electrical load list.xlsx', ['Mark', 'Load description', 'Rated Power (W)', 'Voltage (V)'],
                  ['AHU-01-SF', 'Supply fan', 5500, 400], ['AHU-01-RF', 'Return fan', 2000, 400], ['AHU-2', 'Supply fan', 11000, 400], ['EF-09', 'Exhaust fan', 370, 230])
        self.pdf('HVAC Specification.pdf', ['SECTION 23 05 00', 'COMMON WORK RESULTS FOR HVAC', 'PART 1 - GENERAL', '1.1 WARRANTY', 'A. Two years from handover.'],
                 ['SECTION 23 73 13 - AIR HANDLING UNITS', 'PART 2 - PRODUCTS', '2.1 CASING', 'A. Double skin 50 mm.', 'B. Thermal break profile.', '2.2 DRIVES', 'A. IE3 premium efficiency.'],
                 ['SECTION 23 21 23 - HYDRONIC PUMPS', 'PART 2 - PRODUCTS', '2.1 CASING', 'A. Cast iron.'])


class Conflicts(Case):
    def test_same_tag_is_compared_across_all_files(self):
        self.hvac()
        result = self.run_it()
        self.assertEqual(len(p.snapshot(self.cfg)['items']), 2)  # AHU-01, "AHU 1" and "AHU-01-SF" are one machine.
        self.assertIn(('quantity', 'conflict'), self.kinds('AHU-01'))
        self.assertNotIn(('cooling_capacity', 'conflict'), self.kinds('AHU-01'))  # 30 TR = 105.5 kW, "Capacity" = "Cooling Capacity".
        self.assertNotIn(('motor_power', 'conflict'), self.kinds('AHU-01'))  # 5500 W + 2000 W = 7.5 kW.
        self.assertIn(('cooling_capacity', 'conflict'), self.kinds('AHU-02'))
        self.assertIn(('motor_power', 'conflict'), self.kinds('AHU-02'))
        self.assertTrue(any('EF-09' in ' '.join(c['tags']) for c in p.snapshot(self.cfg)['checks']))  # Electrical fan nobody is buying.
        self.assertLess(len(json.dumps(p.brief(result), ensure_ascii=False)), 6000)

    def test_mixed_workbook_sheet_is_electrical_reference_only(self):
        self.xlsx('MEP BOQ.xlsx', ['Tag', 'Description', 'Qty', 'Motor Power (kW)'], ['P-01', 'Chilled water pump', 2, 15], Electrical=[['Tag', 'Description', 'Motor Power (kW)'], ['P-01', 'Pump', 22]])
        self.run_it()
        self.assertEqual(len(p.snapshot(self.cfg)['items']), 1)
        self.assertIn(('motor_power', 'conflict'), self.kinds('P-01'))

    def test_same_machines_listed_twice_are_questioned_not_added(self):
        self.xlsx('BOQ.xlsx', ['Item', 'Description', 'Unit', 'Qty'], ['1', 'Fan coil unit 2 TR', 'no', 25])
        self.xlsx('FCU Schedule.xlsx', ['Tag', 'Cooling Capacity (kW)', 'Qty'], ['FCU-01', 7, 10], ['FCU-02', 7, 8])
        self.run_it()
        check = next(c for c in p.snapshot(self.cfg)['checks'] if c['kind'] == 'double_count')
        self.assertEqual(check['severity'], 'blocking')
        p.decide(self.cfg, field='quantity_basis', categories=['fcu'], value='schedule', **WHO)
        view = p.snapshot(self.cfg)
        self.assertEqual(([i['tag'] for i in view['items']], len(view['excluded'])), (['FCU-01', 'FCU-02'], 1))
        self.xlsx('FCU Schedule.xlsx', ['Tag', 'Cooling Capacity (kW)', 'Qty'], ['FCU-01', 7, 10], ['FCU-02', 7, 9])
        self.run_it()
        self.assertTrue(any(c['kind'] == 'double_count' for c in p.snapshot(self.cfg)['checks']))  # Totals changed, ask again.

    def test_two_revisions_of_one_boq(self):
        rows = [['Item', 'Description', 'Unit', 'Qty']] + [[str(n), f'Gate valve DN{n}0', 'no', n] for n in range(2, 8)]
        self.xlsx('BOQ rev0.xlsx', *rows)
        self.xlsx('BOQ rev1.xlsx', *rows)
        self.run_it()
        self.assertTrue(any(c['kind'] == 'duplicate_files' for c in p.snapshot(self.cfg)['checks']))
        self.run_it(options={'exclude_files': ['BOQ rev0.xlsx']})
        view = p.snapshot(self.cfg)
        self.assertEqual((len(view['items']), [c for c in view['checks'] if c['kind'] == 'duplicate_files']), (6, []))

    def test_distinct_materials_never_collapse(self):
        self.xlsx('BOQ.xlsx', ['Description', 'Size', 'Qty', 'Unit'], ['Butterfly valve', '1.5', 1, 'no'], ['Butterfly valve', '15', 1, 'no'], ['Gate valve', '15', 1, 'no'])
        self.run_it()
        self.assertEqual(len(p.snapshot(self.cfg)['items']), 3)


class Files(Case):
    def test_everything_not_understood_is_reported(self):
        self.xlsx('BOQ.xlsx', ['Description', 'Qty', 'Unit'], ['Exhaust fan 500 CFM', 3, 'no'], Odd=[['alpha', 'beta'], ['x', 'y'], ['z', 'w']])
        self.xlsx('Mystery schedule.xlsx', ['alpha', 'beta'], ['x', 'y'], ['z', 'w'])
        (self.src / 'plan.dwg').write_bytes(b'not a drawing')
        (self.src / 'broken.xlsx').write_bytes(b'not a workbook')
        self.pdf('Blank drawing.pdf', [])
        result = self.run_it()
        unread = json.dumps(result['files_not_read'] + result['files_partly_read'])
        for name in ('plan.dwg', 'broken.xlsx', 'Mystery schedule.xlsx', 'Odd'):
            self.assertIn(name, unread)
        self.assertEqual(result['items'], 1)

    def test_unchanged_project_costs_nothing(self):
        self.hvac()
        first = self.run_it()
        size = lambda: [closing_count(self.cfg['database'], t) for t in ('records', 'runs', 'master_operator_events', 'master_procurement_sources')]
        before = size()
        again = self.run_it()
        self.assertEqual((again['processed_sources'], again['reused_sources'], size()), (0, 4, before))
        self.assertTrue(all(d['reused'] for d in again['deliveries']))
        self.assertEqual(first['fingerprint'], again['fingerprint'])
        with closing(sqlite3.connect(self.cfg['database'])) as db:
            self.assertEqual({r[0] for r in db.execute('SELECT DISTINCT kind FROM records')}, {'procurement_row', 'specification'})

    def test_old_and_edited_files_are_archived_never_lost(self):
        self.hvac()
        delivery = self.run_it()['deliveries'][0]
        Path(delivery['docx']).write_bytes(b'my own edit')
        self.assertIn('kept with your edits', self.run_it()['deliveries'][0]['status'])
        p.decide(self.cfg, ['AHU-01'], 'quantity', source='BOQ HVAC.xlsx', **WHO)
        self.run_it()
        archive = Path(self.cfg['output_directory']) / 'Archive'
        self.assertIn(b'my own edit', [f.read_bytes() for f in archive.rglob('*.docx')])

    def test_locked_by_a_dead_process_recovers(self):
        self.hvac()
        self.run_it()
        lock = Path(self.cfg['database'] + '.master.lock')
        lock.write_text(json.dumps({'token': 'x', 'pid': 4194301}), encoding='utf-8')
        self.run_it()
        self.assertFalse(lock.exists())

    def test_originals_are_never_touched(self):
        self.hvac()
        before = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in self.src.iterdir()}
        self.run_it()
        self.assertEqual(before, {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in self.src.iterdir()})

    def test_pdf_schedule_table(self):
        from reportlab.lib.pagesizes import A4
        from reportlab.platypus import SimpleDocTemplate, Table
        style = [('GRID', (0, 0), (-1, -1), 1, 'black')]
        SimpleDocTemplate(str(self.src / 'Fan Schedule.pdf'), pagesize=A4).build([Table([['Tag', 'Air Flow (l/s)', 'ESP (Pa)', 'Qty'], ['EF-01', '500', '200', '2'], ['EF-02', '700', '250', '1']], style=style)])
        self.run_it()
        self.assertEqual(self.item('EF-01')['values']['airflow']['value'], 500)
        self.assertIn('page 1', self.item('EF-01')['facts'][0]['place'])


def closing_count(path, table):
    with closing(sqlite3.connect(path)) as db:
        return db.execute('SELECT count(*) FROM ' + table).fetchone()[0]


class Decisions(Case):
    def test_choice_survives_unrelated_edits_and_expires_when_its_value_changes(self):
        self.hvac()
        self.run_it()
        p.decide(self.cfg, ['ahu-1'], 'quantity', source='boq', **WHO)
        self.assertEqual(self.item('AHU-01')['values']['quantity']['value'], 3)
        rows = lambda quantity, extra: self.xlsx('BOQ HVAC.xlsx', ['Equipment', 'Description', 'Capacity (kW)', 'Qty', 'Unit'], ['AHU 1', 'Air handling unit', 105.5, quantity, 'no'],
                                                 ['AHU 2', 'Air handling unit', 90, 1, 'no'], *extra)
        rows(3, [['AHU 3', 'Air handling unit', 50, 1, 'no']])
        self.run_it()
        self.assertEqual(self.item('AHU-01')['values']['quantity']['state'], 'decision')
        rows(4, [])
        self.run_it()
        self.assertEqual(self.item('AHU-01')['values']['quantity']['state'], 'pending')
        self.assertIn(('quantity', 'stale'), self.kinds('AHU-01'))

    def test_own_value_supplier_and_not_required(self):
        self.xlsx('BOQ.xlsx', ['Tag', 'Description', 'Qty', 'Unit'], ['P-01', 'Chilled water pump', 2, 'no'], ['P-02', 'Chilled water pump', 2, 'no'])
        self.run_it()
        self.assertIn(('flow', 'missing'), self.kinds('P-01'))
        p.decide(self.cfg, ['P-01'], 'flow', value=20, unit='L/s', **WHO)
        p.decide(self.cfg, field='flow', categories=['pump'], disposition='supplier_to_propose', **WHO)  # Only P-02 is still open.
        p.decide(self.cfg, field='head', categories=['pump'], disposition='not_required', **WHO)
        self.assertEqual((self.item('P-01')['values']['flow']['value'], self.item('P-02')['values']['flow']['state']), (20, 'supplier_to_propose'))
        self.assertFalse(any(k == 'missing' for _, k in self.kinds('P-01') | self.kinds('P-02')))
        sheet = load_workbook(self.run_it()['deliveries'][0]['xlsx']).worksheets[0]
        text = [[c.value for c in row] for row in sheet.iter_rows(min_row=5)]
        self.assertIn('Flow (L/s)', text[0])
        self.assertEqual([r[text[0].index('Flow (L/s)')] for r in text[1:3]], [20, 'Supplier to propose'])

    def test_exclude_and_recategorize_an_item(self):
        self.xlsx('BOQ.xlsx', ['Description', 'Qty', 'Unit'], ['Special thing', 1, 'no'], ['Exhaust fan', 2, 'no'])
        self.run_it()
        thing = next(i for i in p.snapshot(self.cfg)['items'] if i['category'] == 'other')
        p.decide(self.cfg, [thing['ref']], 'category', value='heat_exchanger', **WHO)
        self.assertEqual(next(i for i in p.snapshot(self.cfg)['items'] if i['id'] == thing['id'])['category'], 'heat_exchanger')
        p.decide(self.cfg, [thing['ref']], 'item', disposition='exclude', **WHO)
        self.assertNotIn(thing['id'], [i['id'] for i in p.snapshot(self.cfg)['items']])
        p.decide(self.cfg, [thing['ref']], 'item', disposition='include', **WHO)
        self.assertIn(thing['id'], [i['id'] for i in p.snapshot(self.cfg)['items']])

    def test_missing_unit(self):
        self.xlsx('Schedule.xlsx', ['Tag', 'Air Flow', 'Qty'], ['EF-01', 500, 1])
        self.run_it()
        self.assertIn(('airflow', 'unit'), self.kinds('EF-01'))
        p.decide(self.cfg, field='airflow', categories=['fan'], unit='L/s', **WHO)
        self.assertEqual((self.item('EF-01')['values']['airflow']['unit'], ('airflow', 'unit') in self.kinds('EF-01')), ('L/s', False))

    def test_guards(self):
        self.hvac()
        self.run_it()
        for wrong in (dict(names=['AHU-01'], field='quantity', source='no such file'), dict(names=['ZZ-99'], field='quantity', value=1), dict(names=['AHU-01'], field='nonsense', value=1),
                      dict(names=['AHU-01'], field='quantity')):
            with self.assertRaises(ValueError):
                p.decide(self.cfg, **wrong, **WHO)
        with self.assertRaises(ValueError):
            p.decide(self.cfg, ['AHU-01'], 'quantity', value=3, statement='', actor='x')
        with self.assertRaises(PermissionError):
            p.run_procurement(self.cfg, executor_role='subagent')
        with self.assertRaises(PermissionError):
            p.record_reasoning(self.cfg, {'role': 'critical_reviewer', 'task_id': 'x', 'basis': 'x', 'fallback_reason': 'x'})
        with self.assertRaises(ValueError):
            p.record_reasoning(self.cfg, {'role': 'equipment_matcher', 'task_id': 'x', 'basis': 'x', 'actual_model': 'any'})

    def test_interpretation_must_be_literal_and_chosen(self):
        self.hvac()
        self.run_it()
        clause = next(c for c in p.snapshot(self.cfg)['specifications']['ahu'] if 'Double skin' in c['text'])
        with self.assertRaises(ValueError):
            p.interpret(self.cfg, 'AHU-01', clause['record_id'], {'thickness': {'value': '60', 'unit': 'mm'}}, clause['text'], 'invented')
        p.interpret(self.cfg, 'AHU-01', clause['record_id'], {'thickness': {'value': '50', 'unit': 'mm'}}, clause['text'], 'casing thickness')
        fact = next(f for f in self.item('AHU-01')['facts'] if f['field'] == 'thickness')
        self.assertIsNone(self.item('AHU-01')['values']['thickness']['value'])
        p.decide(self.cfg, ['AHU-01'], 'thickness', source=fact['link_id'], **WHO)
        self.assertEqual(self.item('AHU-01')['values']['thickness']['value'], '50')


class Packages(Case):
    def settle(self):
        for tag, field, source in (('AHU-01', 'quantity', 'BOQ HVAC'), ('AHU-02', 'cooling_capacity', 'Schedule'), ('AHU-02', 'motor_power', 'Schedule')):
            p.decide(self.cfg, [tag], field, source=source, **WHO)

    def issue(self, **more):
        view = p.snapshot(self.cfg, item_ids=[i['id'] for i in p.snapshot(self.cfg)['items'] if i['category'] == 'ahu'])
        return p.confirm_issue(self.cfg, fingerprint=view['fingerprint'], categories=['ahu'], **{**WHO, **more})

    def test_whole_section_general_clauses_and_rejection(self):
        self.hvac()
        self.run_it()
        texts = lambda: [c['text'] for c in p.snapshot(self.cfg)['specifications']['ahu']]
        self.assertEqual(texts(), ['A. Double skin 50 mm.', 'B. Thermal break profile.', 'A. IE3 premium efficiency.', 'A. Two years from handover.'])
        p.choose_specification(self.cfg, 'exclude', categories=['ahu'], section='23 73 13', clause='2.1.B', **WHO)
        p.choose_specification(self.cfg, 'include', categories=['ahu'], section='23 21 23', **WHO)
        self.assertNotIn('B. Thermal break profile.', texts())
        self.assertIn('A. Cast iron.', texts())
        with self.assertRaises(ValueError):
            p.choose_specification(self.cfg, 'exclude', section='99 99 99', **WHO)
        word = '\n'.join(x.text for x in Document(self.run_it()['deliveries'][0]['docx']).paragraphs)
        self.assertNotIn('Thermal break', word)
        self.assertIn('Two years from handover', word)

    def test_supplier_files_are_numeric_and_carry_nothing_internal(self):
        self.hvac()
        delivery = self.run_it()['deliveries'][0]
        book = load_workbook(delivery['xlsx'])
        rows = [[c.value for c in r] for r in book['Technical Schedule'].iter_rows(min_row=5)]
        head = rows[0]
        self.assertEqual(rows[1][head.index('Qty')], 'TBC')
        self.assertEqual(rows[2][head.index('Qty')], 1)
        self.assertIn('Air flow (l/s)', head)
        self.assertTrue(str(rows[3][head.index('Qty')]).startswith('=SUM('))
        self.assertIn('Price Schedule', book.sheetnames)
        everything = json.dumps([[str(c.value) for c in r] for s in book for r in s]) + '\n'.join(x.text for x in Document(delivery['docx']).paragraphs)
        for secret in ('9999', 'BOQ HVAC', 'Electrical load', 'disagree', 'conflict'):
            self.assertNotIn(secret, everything)
        review = load_workbook(self.run_it()['internal_review'])
        self.assertTrue({'Summary', 'Conflicts', 'Missing', 'Project checks', 'Files', 'Specifications', 'Decisions'} <= set(review.sheetnames))
        self.assertIn('BOQ HVAC.xlsx', json.dumps([[str(c.value) for c in r] for r in review['Conflicts']]))

    def test_text_beginning_with_equals_is_not_a_formula(self):
        (self.src / 'BOQ.csv').write_text('Tag,Description,Qty,Unit\nEF-01,"@SUM(1) exhaust fan",1,no\n', encoding='utf-8')
        cell = load_workbook(self.run_it()['deliveries'][0]['xlsx']).worksheets[0]['C6']
        self.assertEqual((cell.value, cell.data_type), ('@SUM(1) exhaust fan', 's'))

    def test_issue_only_when_settled_confirmed_and_unchanged(self):
        self.hvac()
        self.run_it()
        with self.assertRaisesRegex(ValueError, 'FOR ISSUE blocked'):
            self.issue()
        self.settle()
        with self.assertRaisesRegex(ValueError, 'fingerprint'):
            p.confirm_issue(self.cfg, fingerprint='old', categories=['ahu'], **WHO)
        with self.assertRaises(ValueError):
            self.issue(statement='')
        done = self.issue()
        self.assertFalse(done['sent'])
        self.assertIn('FOR QUOTATION', [c.value for c in load_workbook(done['deliveries'][0]['xlsx']).worksheets[0]['A']])
        path = self.src / 'BOQ HVAC.xlsx'
        path.write_bytes(path.read_bytes() + b' ')
        with self.assertRaisesRegex(ValueError, 'revalidation'):
            self.issue()

    def test_issue_part_of_a_category(self):
        self.hvac()
        self.run_it()
        p.decide(self.cfg, ['AHU-01'], 'quantity', source='BOQ HVAC', **WHO)
        done = self.issue(exclude=['AHU-02'])
        self.assertEqual((done['items'], len(done['excluded_item_ids'])), (1, 1))

    def test_scope_does_not_remove_other_packages(self):
        self.hvac()
        self.xlsx('Pump Schedule.xlsx', ['Tag', 'Description', 'Flow (l/s)', 'Head (m)', 'Qty'], ['P-01', 'Chilled water pump', 20, 25, 2])
        self.run_it()
        result = self.run_it(scope={'categories': ['ahu']})
        self.assertEqual([d['category'] for d in result['deliveries']], ['ahu'])
        self.assertTrue((Path(self.cfg['output_directory']) / 'Packages/Pumps').is_dir())
        self.assertTrue(list((Path(self.cfg['output_directory']) / 'Packages/Pumps').glob('*.xlsx')))


class CommandLine(Case):
    def call(self, *args, code=0):
        done = subprocess.run([sys.executable, '-X', 'utf8', '-B', str(MASTER), 'procurement', *args, '--root', str(self.src)], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return json.loads(done.stdout) if code == 0 else done.stderr

    def test_conversation(self):
        self.hvac()
        self.assertLess(len(json.dumps(self.call('run', '--category', 'تكييفات'))), 6000)
        rows = self.call('status', '--show', 'conflicts')['rows']
        self.assertEqual({(r['item'], r['field']) for r in rows}, {('AHU-01', 'quantity'), ('AHU-02', 'cooling_capacity'), ('AHU-02', 'motor_power')})
        said = ['--statement', 'SYNTHETIC', '--actor', 'Fixture']
        self.call('decide', '--item', 'AHU-01', '--field', 'quantity', '--value', '3', '--unit', 'no', *said)
        self.call('decide', '--item', 'AHU-02', '--field', 'cooling_capacity', '--source', 'Schedule', *said)
        self.assertIn('FOR ISSUE blocked', self.call('issue', '--category', 'ahu', '--fingerprint', self.call('status', '--category', 'ahu', '--item', 'AHU-01', '--item', 'AHU-02')['fingerprint'], *said, code=2))
        self.call('decide', '--item', 'AHU-02', '--field', 'motor_power', '--supplier', *said)
        self.call('spec', '--category', 'ahu', '--section', '23 05 00', '--exclude', *said)
        self.call('run')
        self.assertEqual(self.call('status', '--show', 'blockers', '--category', 'ahu')['rows'], [])
        done = self.call('issue', '--category', 'ahu', '--fingerprint', self.call('status', '--category', 'ahu')['fingerprint'], *said)
        self.assertEqual(done['items'], 2)
        self.call('decide', '--item', 'AHU-01', '--field', 'quantity', *said, code=2)


class Drawings(Case):
    """BOQ length checked against explicitly selected ASCII DXF centerlines."""
    def test_measured_checks(self):
        self.xlsx('BOQ.xlsx', ['Item No', 'Description', 'Service', 'Size', 'Material', 'Quantity (m)', 'Scope'], ['B01', 'Pipe near', 'CHW', 'DN25', 'Steel', 40, 'Level 1'], ['B02', 'Pipe far', 'CHW', 'DN32', 'Steel', 40, 'Level 2'])
        groups = [(0, 'SECTION'), (2, 'HEADER'), (9, '$ACADVER'), (1, 'AC1015'), (9, '$INSUNITS'), (70, 4), (0, 'ENDSEC'), (0, 'SECTION'), (2, 'ENTITIES')]
        for handle, layer, y, length in (('A0', 'CALIBRATION', -1000, 1000), ('B1', 'CHW_DN25', 0, 37000), ('B2', 'CHW_DN32', 10000, 370000)):
            groups += [(0, 'LINE'), (5, handle), (100, 'AcDbEntity'), (8, layer), (100, 'AcDbLine'), (10, 0), (20, y), (30, 0), (11, length), (21, y), (31, 0)]
        for handle, text in (('A1', 'CALIBRATION 1000 mm'), ('A2', 'REVISION: R1')):
            groups += [(0, 'TEXT'), (5, handle), (100, 'AcDbEntity'), (8, 'NOTES'), (100, 'AcDbText'), (10, 0), (20, -5000), (30, 0), (40, 100), (1, text)]
        groups += [(0, 'ENDSEC'), (0, 'EOF')]
        dxf = self.src / 'level.dxf'
        dxf.write_text('\n'.join(str(v) for pair in groups for v in pair) + '\n', encoding='utf-8')
        plans = [{'id': 'check-' + handle, 'item_type': 'pipe', 'boq': {'file': 'BOQ.xlsx', 'sheet': 'Sheet1', 'row': row}, 'scope': scope, 'identity': {'service': 'CHW', 'size': size},
                  'identity_basis': 'synthetic', 'coverage': {'complete': True, 'missing': [], 'basis': 'synthetic'},
                  'drawings': [{'file': 'level.dxf', 'sha256': hashlib.sha256(dxf.read_bytes()).hexdigest(), 'revision': 'R1', 'revision_handle': 'A2', 'revision_basis': 'synthetic', 'scope': scope,
                                'identity': {'service': 'CHW', 'size': size}, 'identity_basis': 'synthetic', 'layer': 'CHW_' + size, 'handles': [handle], 'units': 'mm', 'scale': 1,
                                'calibration': {'handle': 'A0', 'length': 1000, 'unit': 'mm', 'label_handle': 'A1', 'label': 'CALIBRATION 1000 mm'}}]}
                 for row, size, handle, scope in ((2, 'DN25', 'B1', 'Level 1'), (3, 'DN32', 'B2', 'Level 2'))]
        self.run_it(options={'quantity_checks': plans})
        view = p.snapshot(self.cfg)
        self.assertEqual([c['status'] for c in view['quantity_checks']], ['close_within_review_tolerance', 'material_discrepancy'])
        flagged = [i['description'] for i in view['items'] if any(f['kind'] == 'drawing_check' for f in i['findings'])]
        self.assertEqual(flagged, ['Pipe far'])


if __name__ == '__main__':
    unittest.main()
