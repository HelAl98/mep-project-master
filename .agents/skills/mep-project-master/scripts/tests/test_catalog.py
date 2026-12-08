"""Categories, tags, units and header names. Synthetic text only."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from master_project import catalog


class Classification(unittest.TestCase):
    def test_descriptions(self):
        cases = {
            'Wall mounted split air conditioning unit 3 TR': 'split_ac', 'Ducted split unit 5 TR': 'split_ac',
            '4-way cassette indoor unit': 'split_ac', 'VRF outdoor unit 20 HP': 'vrf', 'VRF cassette indoor unit': 'vrf',
            'Packaged rooftop unit 30 TR': 'package_unit', 'Rooftop packaged air conditioning unit': 'package_unit',
            'Fan coil unit 2 TR': 'fcu', 'Chilled water fan coil unit, ceiling concealed': 'fcu',
            'Air handling unit': 'ahu', 'Fresh air handling unit with heat recovery wheel': 'ahu',
            'Air cooled screw chiller': 'chiller', 'Cooling tower': 'cooling_tower', 'Chilled water pump': 'pump',
            'Pump set complete with isolation valves': 'pump', 'Electric fire pump': 'fire_pump', 'Jockey pump': 'fire_pump',
            'Galvanized steel ductwork': 'duct', 'Flexible duct 200mm': 'duct', 'Duct insulation 25mm': 'insulation',
            'Pipe insulation 25mm': 'insulation', 'Pipe support hanger': 'support', 'Stainless steel chemical tank': 'vessel',
            'GRP water tank': 'tank', 'Motorized fire damper': 'damper', 'Volume control damper': 'damper',
            'Butterfly valve DN100 PN16 flanged': 'valve', 'Valve, gate type, 50mm': 'valve', 'Black steel pipe 100mm sch 40': 'pipe',
            'Linear slot diffuser': 'air_outlet', 'Sand trap louver': 'air_outlet', 'Kitchen exhaust fan': 'fan',
            'Sprinkler head, pendent': 'sprinkler', 'Fire hose reel': 'fire_cabinet', 'Electric water heater 80 L': 'water_heater',
            'Pressure gauge': 'instrument', 'VAV box with reheat': 'vav', 'Expansion tank': 'vessel',
            'Supply and install split units': 'split_ac', 'Lighting fixture type A': 'non_mechanical', 'Power cable 4x16': 'non_mechanical',
            'Steel': 'other', 'Delivery within 30 minutes': 'other',
            'توريد وتركيب وحدة تكييف سبليت 3 حصان': 'split_ac', 'توريد وتركيب مواسير حديد أسود': 'pipe', 'عزل مواسير المياه المثلجة': 'insulation',
            'طلمبة مياه مثلجة': 'pump', 'محبس فراشة 4 بوصة': 'valve', 'وحدات مناولة هواء': 'ahu', 'وحدة فان كويل': 'fcu',
            'طلمبة حريق كهربائية': 'fire_pump', 'دكت صاج مجلفن': 'duct', 'شيلر تبريد هواء': 'chiller', 'مراوح شفط': 'fan',
        }
        wrong = {text: (catalog.classify(text), expected) for text, expected in cases.items() if catalog.classify(text) != expected}
        self.assertEqual(wrong, {})

    def test_tag_prefix_and_scope_names(self):
        self.assertEqual([catalog.classify_tag(t) for t in ('AHU-01', 'FCU-G-03', 'DSU-01', 'CHWP-1A', 'DN50', 'PN16')],
                         ['ahu', 'fcu', 'split_ac', 'pump', 'other', 'other'])
        self.assertIn('vrf', catalog.expand_scope(['تكييفات']))
        self.assertEqual(catalog.expand_scope(['Valves']), {'valve'})
        with self.assertRaises(ValueError):
            catalog.expand_scope(['spaceships'])

    def test_tags_are_one_reference_however_written(self):
        self.assertEqual(len({catalog.canonical_tag(t) for t in ('AHU-01', 'ahu 1', 'AHU_001', 'AHU01')}), 1)
        self.assertNotEqual(catalog.canonical_tag('AHU-01'), catalog.canonical_tag('AHU-01A'))
        self.assertNotEqual(catalog.canonical_tag('FCU-1-01'), catalog.canonical_tag('FCU-10-1'))
        self.assertEqual(catalog.expand_tags('AHU-01 to AHU-04'), ['AHU-01', 'AHU-02', 'AHU-03', 'AHU-04'])
        self.assertEqual(catalog.expand_tags('EF-01 ~ 03'), ['EF-01', 'EF-02', 'EF-03'])
        self.assertEqual(catalog.expand_tags('CHWP-01A/B'), ['CHWP-01A', 'CHWP-01B'])
        self.assertEqual(catalog.expand_tags('EF-1, 2 & 3'), ['EF-1', 'EF-2', 'EF-3'])
        self.assertEqual(catalog.expand_tags('AHU-01-02'), ['AHU-01-02'])


class Units(unittest.TestCase):
    def fact(self, value, unit=None):
        return {'value': value, 'unit': unit}

    def test_converted_values(self):
        f = self.fact
        self.assertEqual(catalog.compare('cooling_capacity', f(10, 'TR'), f(35.2, 'kW')), 'same')
        self.assertEqual(catalog.compare('cooling_capacity', f(60000, 'BTU/hr'), f('5 TR')), 'same')
        self.assertEqual(catalog.compare('cooling_capacity', f(120, 'kW'), f(100, 'kW')), 'differ')
        self.assertEqual(catalog.compare('airflow', f('1,000', 'CFM'), f(472, 'L/s')), 'same')
        self.assertEqual(catalog.compare('motor_power', f('7500', 'W'), f('7.5', 'kW')), 'same')
        self.assertEqual(catalog.compare('motor_power', f(10, 'HP'), f(7.5, 'kW')), 'same')
        self.assertEqual(catalog.compare('head', f(20, 'm'), f(196, 'kPa')), 'same')
        self.assertEqual(catalog.compare('quantity', f('2', 'no'), f(3, 'عدد')), 'differ')
        self.assertEqual(catalog.compare('quantity', f(40, 'm'), f(40, 'no')), 'incomparable')
        self.assertEqual(catalog.compare('motor_power', f(7.5, 'kW'), f(11)), 'incomparable')
        self.assertEqual(catalog.compare('voltage', f('400/3/50'), f(400, 'V')), 'same')
        self.assertEqual(catalog.compare('size', f('DN50'), f('50 mm')), 'same')

    def test_commercial_horsepower_is_never_converted_to_cooling(self):
        self.assertIsNone(catalog.base_value('cooling_capacity', 3, 'HP'))
        self.assertIn('nominal_hp', catalog.facts_in_text('وحدة تكييف سبليت 3 حصان', 'split_ac'))

    def test_literal_description_facts(self):
        self.assertEqual(catalog.facts_in_text('Ducted split unit 5 TR', 'split_ac')['cooling_capacity'], {'value': 5, 'unit': 'TR', 'excerpt': '5 TR'})
        pipe = catalog.facts_in_text('Black steel pipe DN100 sch 40', 'pipe')
        self.assertEqual((pipe['size']['value'], pipe['material']['value'], pipe['pipe_schedule']['value']), ('DN100', 'Black steel', 'sch 40'))
        self.assertEqual(catalog.facts_in_text('Elastomeric pipe insulation 25mm', 'insulation')['thickness']['value'], 25)


class Headers(unittest.TestCase):
    def test_names(self):
        cases = {'Cooling Capacity (kW)': 'cooling_capacity', 'Total Cooling Capacity kW': 'cooling_capacity', 'Cooling Total kW': 'cooling_capacity',
                 'Fan L/S': 'airflow', 'Fan ESP Pa': 'esp', 'Rated Power (kW)': 'motor_power', 'Motor kW': 'motor_power', 'Qty': 'quantity', 'QTY.': 'quantity',
                 'Equipment Tag': 'tag', 'Unit No.': 'tag', 'Mark': 'tag', 'Unit': '?', 'Equipment': '?', 'الكمية': 'quantity', 'الوصف': 'description',
                 'Voltage (V)': 'voltage', 'V/Ph/Hz': 'voltage', 'Ext. Static Pressure (Pa)': 'esp', 'Unit Rate (AED)': 'unit_rate', 'Amount': 'amount'}
        wrong = {h: (catalog.resolve_header(h)[0], e) for h, e in cases.items() if catalog.resolve_header(h)[0] != e}
        self.assertEqual(wrong, {})
        self.assertEqual(catalog.resolve_header('Cooling Total kW')[1], 'kW')
        self.assertEqual(catalog.settle_capacity('ahu', 'kW'), 'cooling_capacity')
        self.assertEqual(catalog.settle_capacity('pump', 'L/s'), 'flow')


if __name__ == '__main__':
    unittest.main()
