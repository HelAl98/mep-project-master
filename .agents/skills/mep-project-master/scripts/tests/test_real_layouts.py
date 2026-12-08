"""Layouts taken from a real tender (contents rewritten): BOQ parents, old section files, discipline folders."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from docx import Document
from master_project import office_convert, procurement_evidence as evidence, spec_sections as spec, tables, procurement as p
from test_procurement_items import Case

HEAD = ['Item', 'Description', 'Unit', 'Qty', 'U/P LE', 'T/P LE']
BOQ = [HEAD, [None, 'PLUMBING WORKS'], [None, 'DOMESTIC WATER PIPING INSULATION (15420)'],
       [1, 'Supplying, installing and testing hot water piping insulation, complete all as specified and as shown on the drawings.'],
       ['a', '- 15 mm diam. Piping (15 mm / 1/2" nom. Dia.).', 'M', 900],
       [None, 'PIPING AND FITTING MATERIALS ( 15410 )'],
       [1, 'Supplying, installing and testing copper piping for cold water complete, including galvanized steel hangers, all as per schedule 40.'],
       ['a', '- 15 mm diam. Piping', 'M', 1600],
       [2, 'Supplying, installing, connecting and testing of 65 mm diam. landing valves with all accessories as detailed.', 'No.', 8],
       [None, 'FLOOR DRAINS'], [None, 'Funnel floor drains'], ['b', '- 100 mm Diam', 'No.', 13]]


def pad(rows):
    return [list(r) + [None] * (6 - len(r)) for r in rows]


class Tables(unittest.TestCase):
    def setUp(self):
        self.records, _, _ = tables.extract(pad(BOQ), 'BOQ')

    def test_parent_gives_material_category_and_specification_number(self):
        insulation, pipe, valve, drain = self.records
        self.assertEqual([r['data']['category'] for r in self.records], ['insulation', 'pipe', 'fire_cabinet', 'drain'])
        self.assertNotIn('thickness', insulation['data']['fields'])
        self.assertEqual(insulation['data']['context']['spec_ref'], '15420')
        self.assertEqual(pipe['data']['fields']['material']['value'], 'copper')
        self.assertEqual(pipe['data']['fields']['pipe_schedule']['value'], 'schedule 40')
        self.assertEqual(pipe['data']['context']['full_description'], '15 mm diam. Piping')
        self.assertNotIn('parent', valve['data']['context'])
        self.assertEqual(drain['data']['context']['full_description'], 'FLOOR DRAINS — 100 mm Diam' if not drain['data']['context'].get('sub') else 'Funnel floor drains — 100 mm Diam')

    def test_list_of_drawings_is_not_a_boq(self):
        rows = [['LIST OF DRAWINGS'], ['No.', 'Doc. No.', 'Rev.', 'Description', 'Scale', 'Size', 'Qty'], [1, 'HV01', 0, 'Duct Details', '1:100', 'A1', 1]]
        records, issues, info = tables.extract(rows, 'HVAC')
        self.assertEqual((records, issues, info['status']), ([], [], 'drawing_list'))

    def test_accessories_do_not_decide_the_category(self):
        from master_project import catalog
        self.assertEqual(catalog.classify('Supplying, installing, connecting and testing of AV field equipment including conduits, fittings and supports'), 'other')


class Roles(unittest.TestCase):
    def test_folder_discipline(self):
        role = lambda path: evidence.role_for({'filename': path.split('/')[-1], 'relative_path': path})
        self.assertEqual(role('ELECTRIC/BOQ/BOQ Light C.xls'), 'electrical')
        self.assertEqual(role('Electrical and Mechanical/BOQ.xlsx'), 'boq')
        self.assertEqual(role('HVAC/BOQ.xlsx'), 'boq')


class Specifications(unittest.TestCase):
    def clause(self, file, section, title):
        return {'file': file, 'section': section, 'section_title': title, 'article': None, 'article_title': None}

    def test_general_requirements_of_another_discipline_do_not_travel(self):
        fire = self.clause('Fire/Specs/15012.doc', '15012', 'General Provisions for Fire Protection Works')
        hvac = self.clause('HVAC/Specs/15020.doc', '15020', 'GENERAL PROVISIONS FOR HEATING, VENTILATION AND AIR CONDITIONING WORK')
        wanted = spec.wanted_disciplines('fcu', {'x.xlsx'})
        self.assertIsNone(spec.basis(fire, 'fcu', (), wanted))
        self.assertEqual(spec.basis(hvac, 'fcu', (), wanted), 'general')
        self.assertIsNone(spec.basis(self.clause('ELECTRIC/Specs/16150.doc', '16150', 'PUMP CONTROL EQUIPMENT'), 'pump'))

    def test_section_number_printed_in_the_boq(self):
        clause = self.clause('Plumbing/15420.doc', '15420', 'Domestic water covering')
        self.assertIsNone(spec.basis(clause, 'insulation'))
        self.assertEqual(spec.basis(clause, 'insulation', {'15420'}), 'section')

    def test_one_file_per_section_with_a_damaged_heading(self):
        lines = [{'text': t, 'paragraph': n} for n, t in enumerate(['ECTION   15241', 'Noise and Vibration Criteria', 'and Seismic Control', 'PART 1 - GENERAL', '1 .1\t\tSUBMITTALS', 'A. Data sheets.'], 1)]
        record = spec.parse(lines, '15241')[0]
        self.assertEqual((record['source']['spec_section'], record['data']['section_title'], record['data']['article']), ('15241', 'Noise and Vibration Criteria and Seismic Control', '1.1'))

    def test_two_line_title_and_manufacturer_list(self):
        lines = [{'text': t, 'paragraph': n} for n, t in enumerate(['SECTION 15020', 'GENERAL PROVISIONS FOR HEATING, VENTILATION', 'AND AIR CONDITIONING WORK', 'PART 1 - GENERAL', '1.1 SCOPE', 'A. All.'], 1)]
        self.assertEqual(spec.parse(lines, '15020')[0]['data']['section_title'], 'GENERAL PROVISIONS FOR HEATING, VENTILATION AND AIR CONDITIONING WORK')
        lines = [{'text': t, 'paragraph': n} for n, t in enumerate(['LIST OF MANUFACTURERS', '15875 FAN COIL UNIT', '1. Maker A'], 1)]
        record = next(r for r in spec.parse(lines, 'Approved manufacturers') if 'Maker A' in r['raw_text'])
        self.assertEqual(record['source']['spec_section'], '15875')

    def test_word_numbers_and_tables_are_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / '23 07 00.docx'
            document = Document()
            for text in ('SECTION 23 07 00', 'INSULATION', 'PART 2 - PRODUCTS', '2.1 THICKNESS'):
                document.add_paragraph(text)
            document.add_paragraph('Chilled water pipes:', style='List Number')
            table = document.add_table(rows=2, cols=2)
            for cell, text in zip([c for r in table.rows for c in r.cells], ('Size', 'Thickness', 'DN25', '32 mm')):
                cell.text = text
            document.save(path)
            lines, _ = evidence._docx(path)
        body = spec.parse(lines, path.stem)[0]['raw_text']
        self.assertTrue(body.startswith('1. Chilled water pipes:'))
        self.assertIn('| DN25 | 32 mm', body)


class OldOffice(Case):
    def test_converted_copy_is_read_and_the_original_is_cited(self):
        self.xlsx('tmp.xlsx', HEAD[:4], ['1', 'Air handling unit', 'No.', 3])
        made = (self.src / 'tmp.xlsx').read_bytes()
        (self.src / 'tmp.xlsx').unlink()
        (self.src / 'BOQ old.xls').write_bytes(b'old binary format')

        def fake(cfg, files):
            target = office_convert.location(cfg, files[0])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(made)
        with mock.patch.object(office_convert, 'convert', fake):
            self.run_it()
        item = p.snapshot(self.cfg)['items'][0]
        self.assertEqual((item['category'], item['files']), ('ahu', ['BOQ old.xls']))

    def test_without_office_it_is_reported(self):
        (self.src / 'BOQ old.xls').write_bytes(b'old binary format')
        self.xlsx('BOQ.xlsx', HEAD[:4], ['1', 'Fan coil unit', 'No.', 3])
        with mock.patch.object(office_convert, 'available', lambda kind: False):
            result = self.run_it()
        self.assertIn('BOQ old.xls', str(result['files_not_read']))


class Package(Case):
    def test_pipe_counted_in_pieces_is_questioned_and_grouped_under_its_description(self):
        self.xlsx('BOQ fire.xlsx', HEAD, [1, BOQ[6][1], None, None], ['a', '- 25 mm Dia Piping', 'No.', 2400], ['b', '- 50 mm Dia Piping', 'No.', 190])
        result = self.run_it()
        self.assertEqual(result['missing'][0]['count'], 2)
        first = p.snapshot(self.cfg)['items'][0]
        self.assertTrue(first['group'].startswith('Supplying'))
        from openpyxl import load_workbook
        sheet = load_workbook(next(d['xlsx'] for d in result['deliveries'])).worksheets[0]
        self.assertTrue(str(sheet['B6'].value).startswith('Supplying'))
        self.assertEqual([sheet['C7'].value, sheet['C8'].value], [2400, 190])
        p.decide(self.cfg, categories=['pipe'], field='quantity', unit='m', statement='SYNTHETIC: metres', actor='Fixture engineer')
        item = p.snapshot(self.cfg)['items'][0]
        self.assertEqual((item['values']['quantity']['value'], item['values']['quantity']['unit'], [f for f in item['findings'] if f['field'] == 'quantity']), (2400, 'm', []))
        p.decide(self.cfg, names=[item['id']], field='quantity', value='2500', unit='m', statement='SYNTHETIC: corrected', actor='Fixture engineer')
        self.assertFalse([f for f in p.snapshot(self.cfg)['items'][0]['findings'] if f['kind'] == 'stale'])


# The shared base class has tests of its own only through its subclasses.
del Case

if __name__ == '__main__':
    unittest.main()
