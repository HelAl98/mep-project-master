"""Specification layouts met in real projects; synthetic contents."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from master_project import spec_sections as spec


def clauses(records, file='spec.pdf'):
    return [{'file': file, 'section': r['source']['spec_section'], 'section_title': r['data']['section_title'], 'article': r['data']['article'],
             'article_title': r['data']['article_title'], 'clause': r['source']['clause'], 'page': r['source']['pdf_page'], 'order': r['data']['order'],
             'text': r['raw_text'], 'part': r['data']['part']} for r in records]


CSI = [
    (1, ['TABLE OF CONTENTS', 'SECTION 230500 COMMON WORK RESULTS ........ 2', 'SECTION 232123 HYDRONIC PUMPS ........ 3', 'SECTION 237313 AIR HANDLING UNITS ..... 4']),
    (2, ['Project X Hospital', 'SECTION 230500', 'COMMON WORK RESULTS FOR HVAC', 'PART 1 - GENERAL', '1.1 SUMMARY', 'A. This section applies to all mechanical work.', '230500 - 1']),
    (3, ['Project X Hospital', 'SECTION 232123 - HYDRONIC PUMPS', 'PART 1 - GENERAL', '1.1 SUMMARY', 'A. Pumps for chilled water.', 'PART 2 - PRODUCTS', '2.1 CASING',
         'A. Casing: cast iron, rated for the', 'working pressure of the system and', '232123 - 1']),
    (4, ['Project X Hospital', 'SECTION 232123 - HYDRONIC PUMPS', 'tested at 1.5 times.', '1. Test pressure 16 bar.', '2. Test certificate required.', 'B. Impeller: bronze.',
         '2.2 MOTORS', 'A. IE3 efficiency.', 'END OF SECTION', '232123 - 2']),
    (5, ['Project X Hospital', 'SECTION 237313 - AIR HANDLING UNITS', 'PART 2 - PRODUCTS', '2.1 FANS', 'A. Plug fans, see Section 230500 for general.', '2.2 COILS', 'A. Copper tubes.', '237313 - 1']),
    (6, ['Project X Hospital', 'SECTION 221123 - DOMESTIC WATER PUMPS', 'PART 1 - GENERAL', '1.1 SUMMARY', 'A. Stainless steel pumps.', '221123 - 1']),
]


class Sections(unittest.TestCase):
    def csi(self):
        return clauses(spec.parse(spec.pdf_lines(CSI), 'Mechanical Specification'))

    def test_sections_clauses_and_page_furniture(self):
        found = self.csi()
        self.assertEqual([c['section'] for c in found if c['section'] == '23 05 00'], ['23 05 00'])
        self.assertEqual(next(c for c in found if c['section'] == '23 05 00')['section_title'], 'COMMON WORK RESULTS FOR HVAC')
        casing = next(c for c in found if c['clause'] == '2.1.A' and c['section'] == '23 21 23')
        self.assertEqual(casing['text'], 'A. Casing: cast iron, rated for the working pressure of the system and tested at 1.5 times.\n1. Test pressure 16 bar.\n2. Test certificate required.')
        self.assertFalse(any('Project X Hospital' in c['text'] or '23212' in c['text'] for c in found))

    def test_whole_section_and_general_requirements_for_a_category(self):
        found = self.csi()
        pumps = spec.select(found, 'pump')
        self.assertEqual({c['section'] for c in pumps if c['basis'] == 'section'}, {'23 21 23', '22 11 23'})
        self.assertIn('A. IE3 efficiency.', [c['text'] for c in pumps])  # Does not mention pumps at all.
        self.assertIn('general', {c['basis'] for c in pumps})
        ahu = spec.select(found, 'ahu')
        self.assertEqual([c['text'] for c in ahu if c['basis'] == 'section'], ['A. Plug fans, see Section 230500 for general.', 'A. Copper tubes.'])
        self.assertFalse([c for c in spec.select(found, 'fan') if c['basis'] != 'general'])  # AHU components are not a fan specification.
        self.assertFalse([c for c in spec.select(found, 'sprinkler') if c['section'].startswith('23')])  # HVAC general is not fire-fighting general.

    def test_user_choices(self):
        found = self.csi()
        out = spec.select(found, 'pump', [{'category': 'pump', 'section': '22 11 23', 'decision': 'exclude'}])
        self.assertNotIn('22 11 23', {c['section'] for c in out})
        out = spec.select(found, 'pump', [{'category': None, 'section': '232123', 'clause': '2.1.B', 'decision': 'exclude'}])
        self.assertNotIn('B. Impeller: bronze.', [c['text'] for c in out])
        out = spec.select(found, 'fan', [{'category': 'fan', 'section': '23 73 13', 'article': 'FANS', 'decision': 'include'}])
        self.assertEqual([c['text'] for c in out if c['basis'] == 'user'], ['A. Plug fans, see Section 230500 for general.'])

    def test_mixed_numbered_document(self):
        lines = [{'text': t, 'page': 1} for t in ['1. GENERAL REQUIREMENTS', '1.1 All works shall comply with the authority regulations and codes.', '2. AIR CONDITIONING EQUIPMENT',
                 '2.1 Split Units', 'Units shall be inverter type.', '2.2 Fan Coil Units', 'Units shall be ducted with DC motors.', '3. DUCTWORK', '3.1 Ducts shall be galvanized steel to SMACNA.']]
        found = clauses(spec.parse(lines, 'HVAC specs'))
        split = [c['text'] for c in spec.select(found, 'split_ac')]
        self.assertIn('Units shall be inverter type.', split)
        self.assertNotIn('Units shall be ducted with DC motors.', [c['text'] for c in spec.select(found, 'duct')])
        self.assertIn('3.1 Ducts shall be galvanized steel to SMACNA.', [c['text'] for c in spec.select(found, 'duct')])
        self.assertIn('Units shall be ducted with DC motors.', [c['text'] for c in spec.select(found, 'fcu')])

    def test_document_named_after_one_equipment(self):
        found = clauses(spec.parse([{'text': 'Compressor shall be screw type.', 'paragraph': 1}], 'Chiller_specification'))
        self.assertEqual(len(spec.select(found, 'chiller')), 1)

    def test_arabic_headings(self):
        lines = [{'text': t, 'paragraph': n} for n, t in enumerate(['اشتراطات عامة', 'يلتزم المقاول بالكود المصري.', 'وحدات التكييف السبليت', 'يكون الضاغط من النوع الدوار.', 'الطلمبات', 'تكون الطلمبة من الحديد الزهر.'], 1)]
        found = clauses(spec.parse(lines, 'مواصفات'))
        self.assertEqual([c['text'] for c in spec.select(found, 'split_ac') if c['basis'] == 'section'], ['يكون الضاغط من النوع الدوار.'])
        self.assertEqual([c['text'] for c in spec.select(found, 'pump') if c['basis'] == 'general'], ['يلتزم المقاول بالكود المصري.'])


if __name__ == '__main__':
    unittest.main()
