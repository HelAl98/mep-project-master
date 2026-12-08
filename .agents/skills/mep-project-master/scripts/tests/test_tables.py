"""Table layouts met in real BOQs and schedules; synthetic contents."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from master_project import tables


def values(record):
    return {k: v['value'] for k, v in record['data']['fields'].items()}


class Layouts(unittest.TestCase):
    def read(self, rows, **options):
        return tables.extract(rows, options.pop('sheet', 'Sheet1'), **options)

    def test_two_row_group_header_without_merge_information(self):
        rows = [['FAN COIL UNIT SCHEDULE'], ['Unit', 'Location', 'Cooling', None, 'Fan', None, 'Qty'],
                [None, None, 'Total kW', 'Sensible kW', 'L/S', 'ESP Pa', None], ['FCU-01', 'Room 1', 5.2, 4.1, 300, 30, 10], ['FCU-02', 'Room 2', 7, 5, 400, 30, 4]]
        records, issues, info = self.read(rows)
        self.assertEqual((len(records), issues), (2, []))
        self.assertEqual(values(records[0]), {'tag': 'FCU-01', 'location': 'Room 1', 'cooling_capacity': 5.2, 'sensible_capacity': 4.1, 'airflow': 300, 'esp': 30, 'quantity': 10})
        self.assertEqual(records[0]['data']['fields']['cooling_capacity']['unit'], 'kW')
        self.assertEqual(records[0]['data']['category'], 'fcu')

    def test_merged_header_with_unit_row(self):
        rows = [['Equipment Tag', 'Service', 'Cooling Capacity', None, 'Air Flow', 'Power Supply'], [None, None, 'Total', 'Sensible', None, None],
                [None, None, '(kW)', '(kW)', '(L/s)', '(V)'], ['AHU-01', 'Lobby', 120, 90, 5000, 400]]
        records, _, _ = self.read(rows, merged=[(0, 0, 2, 0), (0, 1, 2, 1), (0, 2, 0, 3)])
        self.assertEqual(values(records[0])['cooling_capacity'], 120)
        self.assertEqual(records[0]['data']['fields']['airflow'], {'value': 5000, 'unit': 'L/s', 'context': None})

    def test_boq_headings_parents_totals_and_prices(self):
        rows = [['Item', 'Description', 'Unit', 'Qty', 'Rate', 'Amount'], [None, 'AIR CONDITIONING', None, None, None, None],
                ['1', 'Supply and install ducted split units complete with thermostat as follows', None, None, None, None],
                ['1.1', '3 TR', 'no', 4, 5000, 20000], ['1.2', '5 TR', 'no', 6, 7000, 42000], ['2', 'Motorized fire damper', 'no', 12, 1, 12], [None, 'Total carried to summary', None, None, None, 62012]]
        records, _, info = self.read(rows)
        self.assertEqual([r['data']['category'] for r in records], ['split_ac', 'split_ac', 'damper'])
        self.assertEqual(records[1]['data']['fields']['cooling_capacity']['value'], 5)
        self.assertIn('ducted split', records[0]['data']['context']['parent'])
        self.assertNotIn('parent', records[2]['data']['context'])
        self.assertNotIn('unit_rate', records[0]['data']['fields'])
        self.assertEqual((info['headings'], records[0]['data']['fields']['quantity']['unit']), (2, 'no'))

    def test_second_table_lower_in_the_same_sheet(self):
        rows = [['AHU SCHEDULE'], ['Tag', 'Air Flow (L/s)', 'Qty'], ['AHU-01', 5000, 1], [None, None, None], ['PUMP SCHEDULE'], ['Tag', 'Flow (L/s)', 'Head (m)', 'Qty'], ['P-01', 20, 25, 2]]
        records, _, _ = self.read(rows)
        self.assertEqual([(values(r)['tag'], r['data']['category']) for r in records], [('AHU-01', 'ahu'), ('P-01', 'pump')])
        self.assertEqual(values(records[1])['head'], 25)

    def test_sideways_schedule(self):
        rows = [['CHILLER SCHEDULE', None, None, None], ['Tag', None, 'CH-01', 'CH-02'], ['Cooling capacity', 'kW', 900, 950], ['Power input', 'kW', 250, 260], ['Refrigerant', None, 'R134a', 'R134a'], ['Weight', 'kg', 8000, 8100]]
        records, _, _ = self.read(rows)
        self.assertEqual([values(r)['tag'] for r in records], ['CH-01', 'CH-02'])
        self.assertEqual(values(records[1])['cooling_capacity'], 950)
        self.assertEqual(records[0]['data']['fields']['cooling_capacity']['unit'], 'kW')

    def test_equipment_column_is_a_tag_column(self):
        records, _, _ = self.read([['Equipment', 'Description', 'Rated Power (kW)', 'Voltage (V)'], ['AHU-01', 'AHU supply fan', 11, 380]])
        self.assertEqual((values(records[0])['tag'], values(records[0])['motor_power']), ('AHU-01', 11))

    def test_tag_range_and_its_quantity(self):
        records, issues, _ = self.read([['Tag', 'Description', 'Qty'], ['EF-01 to EF-03', 'Toilet exhaust fan', 3], ['SF-01 to SF-02', 'Supply fan', 5]])
        self.assertEqual([values(r)['tag'] for r in records], ['EF-01', 'EF-02', 'EF-03', 'SF-01', 'SF-02'])
        self.assertEqual(values(records[0])['quantity'], 1)
        self.assertNotIn('quantity', values(records[3]))
        self.assertTrue(any(i['code'] == 'TAG_RANGE_QUANTITY_MISMATCH' for i in issues))

    def test_unknown_layout_is_reported_never_dropped(self):
        records, issues, info = self.read([['alpha', 'beta'], ['x', 'y'], ['z', 'w']])
        self.assertEqual((info['status'], issues[0]['code']), ('not_understood', 'MAPPING_NEEDED'))
        self.assertTrue(all(r['kind'] == 'table_row' for r in records))

    def test_arabic_boq(self):
        rows = [['م', 'البيان', 'الوحدة', 'الكمية', 'الفئة', 'الإجمالي'], [1, 'توريد وتركيب وحدة تكييف سبليت 3 حصان', 'عدد', 10, None, None], [2, 'توريد وتركيب مواسير حديد أسود قطر 4 بوصة', 'م.ط', 50, None, None]]
        records, _, _ = self.read(rows)
        self.assertEqual([r['data']['category'] for r in records], ['split_ac', 'pipe'])
        self.assertEqual(records[0]['data']['fields']['quantity']['unit'], 'عدد')

    def test_explicit_mapping_still_wins(self):
        rows = [['Alpha', 'Beta', 'Gamma'], ['Gate valve', 'DN50', 4]]
        records, _, _ = self.read(rows, explicit={'header_row': 1, 'columns': {'Alpha': 'description', 'Beta': 'size', 'Gamma': 'quantity'}, 'constants': {'service': 'CHW'}})
        self.assertEqual(values(records[0]), {'description': 'Gate valve', 'size': 'DN50', 'quantity': 4, 'service': 'CHW'})

    def test_workbook_reading(self):
        try:
            from openpyxl import Workbook
        except ImportError:
            self.skipTest('openpyxl')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'x.xlsx'
            book = Workbook()
            sheet = book.active
            sheet.append(['Tag', 'Description', 'Qty'])
            sheet.append(['AHU-01', 'Air handling unit', '=1+1'])
            sheet.merge_cells('A4:C4')
            book.create_sheet('secret').sheet_state = 'hidden'
            book.save(path)
            sheets = tables.read_workbook(path)
            self.assertTrue(sheets[1]['hidden'])
            records, issues, _ = tables.extract(sheets[0]['rows'], 'Sheet', merged=sheets[0]['merged'], uncalculated=sheets[0]['uncalculated'])
            self.assertEqual(issues[0]['code'], 'FORMULA_NOT_CALCULATED')
            self.assertNotIn('quantity', records[0]['data']['fields'])


if __name__ == '__main__':
    unittest.main()
