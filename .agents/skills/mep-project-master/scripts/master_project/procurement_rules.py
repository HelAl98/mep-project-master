"""Validation of the project options the Main Agent may save."""
import re

from . import catalog

ALLOWED = {'scope', 'mappings', 'roles', 'exclude_files', 'identity_fields', 'accepted_checks', 'specification_rules', 'specification_limit',
           'quantity_checks', 'quantity_tolerances', 'automatic_until_human_decision'}
ROLES = ('boq', 'schedule', 'specification', 'electrical', 'bms', 'drawing', 'datasheet', 'unclassified')


def validate_options(options):
    if not isinstance(options, dict) or set(options) - ALLOWED:
        raise ValueError('Unsupported procurement options: ' + ', '.join(sorted(set(options) - ALLOWED)) if isinstance(options, dict) else 'Options must be a JSON object')
    catalog.expand_scope((options.get('scope') or {}).get('categories'))
    for name in ('exclude_files', 'identity_fields', 'accepted_checks'):
        if not all(isinstance(v, str) for v in options.get(name, [])):
            raise ValueError(name + ' must be a list of names')
    for file, role in options.get('roles', {}).items():
        if role not in ROLES:
            raise ValueError('Unknown role for ' + file + ': ' + str(role) + '. Use one of ' + ', '.join(ROLES))
    for rule in options.get('specification_rules', []):
        if not isinstance(rule.get('items'), dict) or not isinstance(rule.get('requirements'), dict):
            raise ValueError('Specification rules need items and requirements')
        if set(rule['items']) - {'categories'} or set(rule['requirements']) - {'sections'}:
            raise ValueError('Specification rules support items.categories and requirements.sections; use "procurement spec" for single clauses')
        catalog.expand_scope(rule['items'].get('categories'))
        for pattern in rule['requirements'].get('sections', []):
            re.compile(pattern)
    plans = options.get('quantity_checks', [])
    if not isinstance(plans, list) or any(not p.get('id') for p in plans) or len({p['id'] for p in plans}) != len(plans):
        raise ValueError('Quantity checks require unique stable IDs')
    for tolerance in options.get('quantity_tolerances', {}).values():
        from .procurement_geometry import number
        if any(number(tolerance.get(k, 0)) < 0 for k in ('relative', 'absolute')):
            raise ValueError('Review tolerances must be finite and nonnegative')
