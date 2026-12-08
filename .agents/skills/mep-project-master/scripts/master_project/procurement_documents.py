"""Supplier package per category (Excel + Word) and one internal review workbook.

Supplier files never carry internal conflicts, other files' names, prices or decisions.
"""
from datetime import datetime
from collections import Counter
import json
from pathlib import Path
import re
import shutil

from .common import encoded, key, sha
from . import catalog
from .procurement_items import category_fingerprint, issue_blockers, show

DRAFT, ISSUE = 'DRAFT - FOR REVIEW, NOT FOR PRICING', 'FOR QUOTATION'
PENDING = {'pending': 'TBC', 'missing': '', 'supplier_to_propose': 'Supplier to propose', 'not_required': 'N/A'}
OFFER = ['Offered brand', 'Offered model', 'Country of origin', 'Offered capacity', 'Comply (Yes/No)', 'Deviations', 'Delivery (weeks)', 'Warranty (years)']
DARK, LIGHT, OFFER_FILL, RED, AMBER = '163F4A', 'E8F0F2', 'FFF7DF', 'FBE3E0', 'FFF1CC'


def folder_name(category):
    return re.sub(r'[^\w &-]+', ' ', catalog.category(category)['name']).strip() or 'Other'


# ---------------------------------------------------------------- Excel helpers

def _put(sheet, row, column, value, *, formula=False):
    cell = sheet.cell(row, column)
    if isinstance(value, (list, dict)):
        value = encoded(value)
    if isinstance(value, str):
        value = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', value)
    cell.value = value
    if isinstance(value, str) and not formula:
        cell.data_type = 's'  # Project text beginning with = + - @ is never executed.
    return cell


def _style(sheet, header_row, widths):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    thin = Side(style='thin', color='BFCBD0')
    for row in sheet.iter_rows(min_row=header_row, max_row=max(header_row, sheet.max_row)):
        for cell in row:
            cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
            cell.alignment = Alignment(vertical='top' if cell.row > header_row else 'center', wrap_text=True,
                                       horizontal='center' if cell.row == header_row or isinstance(cell.value, (int, float)) else None)
            if cell.row == header_row:
                cell.fill = PatternFill('solid', fgColor=DARK)
                cell.font = Font(name='Calibri', bold=True, color='FFFFFF')
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.row_dimensions[header_row].height = 34
    sheet.sheet_view.showGridLines = False
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.print_title_rows = f'{header_row}:{header_row}'


def _banner(sheet, lines, columns):
    from openpyxl.styles import Font
    for index, (text, size, color) in enumerate(lines, 1):
        cell = _put(sheet, index, 1, text)
        cell.font = Font(name='Calibri', size=size, bold=size > 11, color=color)
        sheet.merge_cells(start_row=index, start_column=1, end_row=index, end_column=max(2, columns))


def _column_unit(field, group):
    """One unit per column when every value converts safely."""
    values = [i['values'][field] for i in group if i['values'].get(field, {}).get('state') in ('source', 'decision', 'user')]
    info = catalog.field_info(field)
    if not values or not info['dimension']:
        return None
    units = [v['unit'] or catalog.number(v['value'])[1] for v in values]
    if not any(units):
        return None
    target = Counter(u for u in units if u).most_common(1)[0][0]
    return target if any(catalog.in_unit(field, v['value'], u, target) is not None for v, u in zip(values, units)) else None


def display(item, field, unit=None):
    """Cell value for a supplier: a real number wherever possible."""
    value = item['values'].get(field)
    if value is None:
        return ''
    if value['state'] in PENDING:
        open_point = any(f['field'] == field and f['kind'] == 'missing' for f in item['findings'])
        return 'TBC' if value['state'] == 'missing' and open_point else PENDING[value['state']]
    amount, inline = catalog.number(value['value'])
    written = value['unit'] or inline
    if unit and amount is not None:
        if catalog.unit_key(written) == catalog.unit_key(unit):
            converted = amount
        else:
            converted = catalog.in_unit(field, value['value'], written, unit) if written else None
        if converted is not None:
            converted = round(converted, 2)
            return int(converted) if float(converted).is_integer() else converted
        return show(value['value'], written)
    if amount is not None and (not written or field == 'nominal_hp'):
        return int(amount) if amount.is_integer() else amount
    return show(value['value'], written if amount is not None and not inline else None) if field != 'quantity' else (int(amount) if amount is not None and amount.is_integer() else amount if amount is not None else str(value['value']))


def quantity_unit(item):
    unit = item['values'].get('quantity', {}).get('unit')
    if not unit:
        unit = next((f['value'] for f in item['facts'] if f['field'] == 'quantity_unit'), None)
    return unit or ('No.' if catalog.category(item['category'])['kind'] == 'equipment' else '')


def _layout(group):
    """[(heading, None) | (None, item)]: the BOQ description stands once above its size lines."""
    result, current = [], None
    for item in group:
        if item['group'] != current:
            current = item['group']
            if current:
                result.append((current, None))
        result.append((None, item))
    return result


def _titles(sheet, rows, column, last, width):
    from openpyxl.styles import Alignment, Font, PatternFill
    for row in rows:
        text = str(sheet.cell(row, column).value or '')
        sheet.merge_cells(start_row=row, start_column=column, end_row=row, end_column=last)
        for c in range(1, last + 1):
            sheet.cell(row, c).fill = PatternFill('solid', fgColor=LIGHT)
        sheet.cell(row, column).font = Font(name='Calibri', bold=True, color=DARK)
        sheet.cell(row, column).alignment = Alignment(wrap_text=True, vertical='top')
        sheet.row_dimensions[row].height = min(390, 16 * (1 + len(text) // max(40, int(width * .95))))


def supplier_workbook(view, category, group, path, label):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    entry = catalog.category(category)
    required = entry['key_fields']
    fields = [f for f in entry['columns'] if f in required or any(i['values'].get(f, {}).get('state') not in (None, 'missing') for i in group)]
    if any(i['location'] for i in group) and 'location' not in fields:
        fields.append('location')
    units = {f: _column_unit(f, group) for f in fields}
    tagged = any(i['tag'] for i in group)
    book = Workbook()
    sheet = book.active
    sheet.title = 'Technical Schedule'
    headers = ['S/N'] + (['Tag'] if tagged else []) + ['Description', 'Qty', 'Unit'] + [
        catalog.field_info(f)['label'] + (' (' + units[f] + ')' if units[f] else '') for f in fields] + OFFER
    _banner(sheet, [(view['project_name'], 14, DARK), (entry['name'] + ' - Technical Schedule', 13, DARK), (label, 11, 'B3261E' if label == DRAFT else '1E6B3A')], len(headers))
    for column, text in enumerate(headers, 1):
        _put(sheet, 5, column, text)
    first = 6
    layout = _layout(group)
    titles = [first + n for n, (_, item) in enumerate(layout) if item is None]
    serial = 0
    for index, (text, item) in enumerate(layout):
        if item is None:
            _put(sheet, first + index, 3 if tagged else 2, text)
            continue
        serial += 1
        values = [serial] + ([item['tag'] or ''] if tagged else []) + [item['description'], display(item, 'quantity'), quantity_unit(item)] + [
            (item['location'] or '') if f == 'location' else display(item, f, units[f]) for f in fields]
        for column, value in enumerate(values, 1):
            _put(sheet, first + index, column, value)
    last = first + len(layout) - 1
    quantity = headers.index('Qty') + 1
    letter = get_column_letter(quantity)
    _style(sheet, 5, [6] + ([14] if tagged else []) + [44, 9, 9] + [15] * len(fields) + [17] * len(OFFER))
    for row in range(5, last + 1):
        for column in range(len(headers) - len(OFFER) + 1, len(headers) + 1):
            if row > 5:
                sheet.cell(row, column).fill = PatternFill('solid', fgColor=OFFER_FILL)
            else:
                sheet.cell(row, column).fill = PatternFill('solid', fgColor='8A6D1F')
    _titles(sheet, titles, 3 if tagged else 2, len(headers), 44 + 18 + 15 * len(fields) + 17 * len(OFFER))
    same = len({catalog.unit_key(quantity_unit(i)) for i in group}) == 1
    if same and len(group) > 1:
        _put(sheet, last + 1, quantity - 1, 'Total').font = Font(bold=True)
        _put(sheet, last + 1, quantity, f'=SUM({letter}{first}:{letter}{last})', formula=True).font = Font(bold=True)
    sheet.freeze_panes = letter + str(first)
    sheet.auto_filter.ref = f'A5:{get_column_letter(len(headers))}{last}'
    price = book.create_sheet('Price Schedule')
    heads = ['S/N'] + (['Tag'] if tagged else []) + ['Description', 'Qty', 'Unit', 'Unit price', 'Total price', 'Currency', 'Remarks']
    _banner(price, [(view['project_name'], 14, DARK), (entry['name'] + ' - Price Schedule (to be filled by the supplier)', 13, DARK), (label, 11, 'B3261E' if label == DRAFT else '1E6B3A')], len(heads))
    for column, text in enumerate(heads, 1):
        _put(price, 5, column, text)
    q, p, t = (heads.index(n) + 1 for n in ('Qty', 'Unit price', 'Total price'))
    serial = 0
    for index, (text, item) in enumerate(layout):
        row = first + index
        if item is None:
            _put(price, row, 3 if tagged else 2, text)
            continue
        serial += 1
        for column, value in enumerate([serial] + ([item['tag'] or ''] if tagged else []) + [item['description'], display(item, 'quantity'), quantity_unit(item)], 1):
            _put(price, row, column, value)
        ql, pl = get_column_letter(q), get_column_letter(p)
        _put(price, row, t, f'=IF(AND(ISNUMBER({ql}{row}),ISNUMBER({pl}{row})),{ql}{row}*{pl}{row},"")', formula=True)
    _style(price, 5, [6] + ([14] if tagged else []) + [50, 9, 9, 14, 16, 10, 34])
    _titles(price, titles, 3 if tagged else 2, len(heads), 140)
    _put(price, last + 1, p, 'Total').font = Font(bold=True)
    _put(price, last + 1, t, f'=SUM({get_column_letter(t)}{first}:{get_column_letter(t)}{last})', formula=True).font = Font(bold=True)
    price.freeze_panes = 'A6'
    book.save(path)


# ---------------------------------------------------------------- Word

def _arabic(text):
    letters = re.findall(r'[A-Za-zء-ي]', text)
    return bool(letters) and sum('ء' <= c <= 'ي' for c in letters) > len(letters) / 2


def _paragraph(document, text, style=None):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', text)
    paragraph = document.add_paragraph(text, style)
    if _arabic(text):
        paragraph._p.get_or_add_pPr().append(OxmlElement('w:bidi'))
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    return paragraph


def _clauses(document, clauses):
    from docx.shared import Inches, Pt, RGBColor
    section = article = None
    for clause in clauses:
        here = (clause['file'], clause['section'], clause['section_title'])
        if here != section:
            section, article = here, None
            number = clause['section'] if clause['section'] and re.match(r'\d', clause['section']) else None
            title = ' - '.join(p for p in ('Section ' + number if number else None, clause['section_title']) if p)
            _paragraph(document, title or 'Section', 'Heading 2')
        this = (clause['article'], clause['article_title'])
        if this != article:
            article = this
            title = ' '.join(p for p in this if p)
            if title:
                _paragraph(document, title, 'Heading 3')
            if clause['page']:
                note = document.add_paragraph()
                run = note.add_run('Project specification, page ' + str(clause['page']))
                run.font.size, run.font.color.rgb, run.italic = Pt(8.5), RGBColor(0x70, 0x7A, 0x80), True
                note.paragraph_format.space_after = Pt(2)
                note.paragraph_format.keep_with_next = True
        rows = []
        for index, line in enumerate(clause['text'].split('\n') + ['']):
            if line.startswith('| '):
                rows.append([c.strip() for c in line[2:].split(' | ')])
                continue
            if rows:
                width = max(map(len, rows))
                table = document.add_table(rows=0, cols=width)
                table.style = 'Table Grid'
                for row in rows:
                    for cell, value in zip(table.add_row().cells, row):
                        cell.text = value
                _paragraph(document, '')
                rows = []
            if line:
                paragraph = _paragraph(document, line)
                paragraph.paragraph_format.left_indent = Inches(.25 if index == 0 else .55)


def supplier_document(view, category, group, path, label):
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor
    entry = catalog.category(category)
    document = Document()
    page = document.sections[0]
    page.top_margin = page.bottom_margin = Inches(.8)
    page.left_margin = page.right_margin = Inches(.9)
    for name, size in (('Normal', 10.5), ('Title', 20), ('Heading 1', 15), ('Heading 2', 12.5), ('Heading 3', 11)):
        style = document.styles[name]
        style.font.name, style.font.size = 'Calibri', Pt(size)
        if style.element.rPr is not None and style.element.rPr.rFonts is not None:
            for attribute in ('w:asciiTheme', 'w:hAnsiTheme'):
                style.element.rPr.rFonts.attrib.pop(qn(attribute), None)
        style.font.color.rgb = RGBColor(0x16, 0x3F, 0x4A) if name != 'Normal' else RGBColor(0x1C, 0x1C, 0x1C)
    document.styles['Normal'].paragraph_format.space_after = Pt(5)
    _paragraph(document, entry['name'] + ' - Technical Specification', 'Title')
    _paragraph(document, 'Project: ' + view['project_name'])
    run = document.add_paragraph().add_run(label)
    run.bold, run.font.color.rgb = True, RGBColor(0xB3, 0x26, 0x1E) if label == DRAFT else RGBColor(0x1E, 0x6B, 0x3A)
    document.add_heading('1. Scope of supply', 1)
    tagged = any(i['tag'] for i in group)
    heads = ['S/N'] + (['Tag'] if tagged else []) + ['Description', 'Qty', 'Unit']
    table = document.add_table(rows=1, cols=len(heads))
    table.style = 'Table Grid'
    table.autofit = False
    widths = [.5] + ([1.1] if tagged else []) + [3.7 if tagged else 4.8, .7, .7]
    for cell, text in zip(table.rows[0].cells, heads):
        cell.text = ''
        head = cell.paragraphs[0].add_run(text)
        head.bold, head.font.color.rgb = True, RGBColor(255, 255, 255)
        shade = OxmlElement('w:shd')
        for attribute, value in (('w:val', 'clear'), ('w:color', 'auto'), ('w:fill', DARK)):
            shade.set(qn(attribute), value)
        cell._tc.get_or_add_tcPr().append(shade)
    repeat = OxmlElement('w:tblHeader')
    repeat.set(qn('w:val'), 'true')
    table.rows[0]._tr.get_or_add_trPr().append(repeat)
    index = 0
    for text, item in _layout(group):
        if item is None:
            row = table.add_row()
            cell = row.cells[0].merge(row.cells[-1])
            cell.text = text
            for run in cell.paragraphs[0].runs:
                run.bold = True
            continue
        index += 1
        for cell, value in zip(table.add_row().cells, [index] + ([item['tag'] or ''] if tagged else []) + [item['description'], display(item, 'quantity'), quantity_unit(item)]):
            cell.text = str(value)
    for row in table.rows:
        merged = len({id(c._tc) for c in row.cells}) == 1
        for cell, width in zip(row.cells, [sum(widths)] if merged else widths):
            cell.width = Inches(width)
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.space_after = Pt(1)
    _paragraph(document, '')
    _paragraph(document, 'Read together with the Technical Schedule (Excel). Any deviation must be listed in the schedule.')
    clauses = view['specifications'].get(category, [])
    own, general = [c for c in clauses if c['basis'] != 'general'], [c for c in clauses if c['basis'] == 'general']
    number = 2
    for title, chosen in (('Technical requirements', own), ('General requirements', general)):
        if chosen:
            document.add_heading(f'{number}. {title}', 1)
            number += 1
            _clauses(document, chosen)
    if not own:
        _paragraph(document, 'No project specification section was found for this equipment.' if label == DRAFT else
                   'No project specification section applies; submit the manufacturer technical data for review.')
    footer = page.footer.paragraphs[0]
    footer.add_run(view['project_name'] + ' | ' + entry['name'] + ' | ' + label + ' | Page ')
    field = OxmlElement('w:fldSimple')
    field.set(qn('w:instr'), 'PAGE')
    footer._p.append(field)
    document.save(path)


# ---------------------------------------------------------------- internal review

def internal_workbook(view, path):
    from openpyxl import Workbook
    from openpyxl.styles import PatternFill
    book = Workbook()

    def sheet(title, headers, rows, widths, color=None):
        page = book.create_sheet(title)
        for column, text in enumerate(headers, 1):
            _put(page, 1, column, text)
        for index, row in enumerate(rows, 2):
            for column, value in enumerate(row, 1):
                _put(page, index, column, value)
        _style(page, 1, widths)
        if rows:
            page.auto_filter.ref = page.dimensions
            for row in range(2, len(rows) + 2):
                fill = color(rows[row - 2]) if color else None
                if fill:
                    page.cell(row, 1).fill = PatternFill('solid', fgColor=fill)
        page.freeze_panes = 'A2'
        return page
    book.remove(book.active)
    name = lambda c: catalog.category(c)['name'] if c else 'Project'
    label = lambda i: i['tag'] or i['description'][:60]
    groups = {}
    for item in view['items']:
        groups.setdefault(item['category'], []).append(item)
    count = lambda group, *kinds: sum(f['kind'] in kinds and f['status'] == 'Pending' for i in group for f in i['findings'])
    sheet('Summary', ['Category', 'Arabic', 'Lines', 'Conflicts', 'Missing / unit / to decide', 'Specification clauses', 'Project checks', 'Ready to issue'],
          [[name(c), catalog.category(c)['name_ar'], len(g), count(g, 'conflict', 'drawing_check'), count(g, 'missing', 'unit', 'unresolved', 'stale'), len(view['specifications'].get(c, [])),
            sum(k['category'] == c for k in view['checks']),
            'Yes' if not any(b.get('category') == c for b in issue_blockers(view)) else 'No'] for c, g in groups.items()], [30, 24, 9, 11, 18, 18, 14, 14])
    sheet('Conflicts', ['Category', 'Item', 'What', 'Problem', 'Values and where they are written', 'Status'],
          [[name(i['category']), label(i), f['label'], f['message'], '\n'.join(v['value'] + '  <-  ' + v['place'] for v in f['values']), f['status']]
           for i in view['items'] for f in i['findings'] if f['kind'] in ('conflict', 'difference', 'check', 'drawing_check')],
          [24, 22, 20, 46, 80, 12], lambda r: RED if r[3].startswith(('Files disagree', 'Drawing')) else AMBER)
    sheet('Missing', ['Category', 'Item', 'Description', 'What', 'Problem', 'Must be answered before issue'],
          [[name(i['category']), label(i), i['description'], f['label'], f['message'], 'Yes' if f['blocking'] else 'No']
           for i in view['items'] for f in i['findings'] if f['kind'] in ('missing', 'unit', 'unresolved', 'stale')], [24, 22, 46, 22, 46, 16])
    sheet('Project checks', ['Category', 'Type', 'Finding', 'Tags / rows', 'Must be answered', 'Check ID'],
          [[name(c['category']), c['kind'].replace('_', ' '), c['message'], ', '.join(c['tags'][:200]), 'Yes' if c['severity'] == 'blocking' else 'No', c['id']] for c in view['checks']],
          [24, 20, 70, 70, 16, 14], lambda r: RED if r[4] == 'Yes' else None)
    sheet('Items and sources', ['Category', 'Item', 'Description', 'Field', 'Value used', 'State', 'Value written', 'Unit', 'Where', 'Document type'],
          [[name(i['category']), label(i), i['description'], catalog.field_info(f['field'])['label'],
            show(*(i['values'][f['field']][k] for k in ('value', 'unit'))) if f['field'] in i['values'] and i['values'][f['field']]['value'] is not None else '',
            i['values'].get(f['field'], {}).get('state', ''), f['value'], f['unit'] or '', f['place'] + (' (inside the description)' if f.get('derived_from') else ''), f['role']]
           for i in view['items'] for f in i['facts'] if f['field'] in catalog.load()['fields'] and f['field'] not in ('tag', 'description', 'item_number', 'quantity_unit')],
          [24, 20, 40, 22, 18, 12, 18, 10, 56, 14])
    sheet('Specifications', ['File', 'Section', 'Title', 'First page', 'Clauses', 'Used for'],
          [[s['file'], s['section'] or '', s['title'] or '', s['page'] or '', s['clauses'], ', '.join(map(name, s['categories'])) or 'NOT USED'] for s in view['sections']],
          [44, 14, 50, 11, 10, 60], lambda r: AMBER if r[5] == 'NOT USED' else None)
    sheet('Files', ['File', 'Understood as', 'Result', 'Part', 'Part result', 'Lines taken', 'Columns not understood', 'Note'],
          [[f['file'], f['role'], 'Read' if f['status'] == 'STORED' else 'NOT READ', p.get('sheet', ''), p.get('status', '').replace('_', ' '), p.get('items', 0) or p.get('clauses', 0),
            ', '.join(p.get('unknown_columns', [])), '\n'.join(g['message'] for g in f['gaps'])] for f in view['coverage'] for p in (f['parts'] or [{}])],
          [50, 16, 12, 26, 16, 12, 40, 70], lambda r: RED if r[2] == 'NOT READ' or r[4] == 'not understood' else None)
    sheet('Decisions', ['Item', 'Field', 'Decision', 'Value', 'Unit', 'Your words', 'By', 'Date', 'Validity'],
          [[label(i), d['field'], d['disposition'], d['value'] if d['value'] is not None else (d.get('source') or {}).get('value'), d['unit'] or '', d['statement'], d['actor'],
            (d.get('created_at') or '')[:16], d['validity']] for i in view['items'] + view['excluded'] for d in i['decisions']], [24, 20, 20, 16, 10, 60, 16, 18, 22])
    sheet('Left out', ['Item', 'Category', 'Reason', 'Files'],
          [[label(i), name(i['category']), i['excluded'], ', '.join(i['files'])] for i in view['excluded']] +
          [[n['description'], 'Not mechanical', 'Not mechanical scope', ', '.join(n['files'])] for n in view['non_mechanical']], [50, 24, 40, 60])
    if view['quantity_checks']:
        sheet('Drawing quantity checks', ['BOQ quantity', 'Unit', 'Measured', 'Horizontal', 'Risers', 'Difference', 'Status', 'Limitations', 'Drawings'],
              [[(c.get('boq') or {}).get('original_value'), c['unit'], c['drawing_quantity'], c['horizontal_quantity'], c['verified_riser_quantity'], c['difference'], c['status'],
                '; '.join(c['coverage'].get('missing', []) + c['limitations']), ' | '.join(d['file'] + ' rev ' + d['revision'] for d in c['drawing_references'])]
               for c in view['quantity_checks']], [13, 8, 12, 12, 10, 12, 28, 60, 40])
    book.save(path)


# ---------------------------------------------------------------- writing to disk

class _Outputs:
    """Rewrites a file only when its content basis changed; older or user-edited copies are archived."""
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        marker = self.root / '.mep-registry-output.json'
        if not marker.is_file():
            marker.write_text(encoded({'generated_output': True}), encoding='utf-8')
        self.index = self.root / '.mep-render.json'
        self.known = json.loads(self.index.read_text(encoding='utf-8')) if self.index.is_file() else {}
        self.stamp = datetime.now().strftime('%Y-%m-%d %H%M%S')
        self.touched = set()

    def _archive(self, path):
        target = self.root / 'Archive' / self.stamp / path.relative_to(self.root)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(target))

    def write(self, relative, basis, writer):
        path = self.root / relative
        name = relative.as_posix()
        self.touched.add(name)
        saved = self.known.get(name, {})
        if path.is_file() and saved.get('basis') == basis:
            return {'path': str(path), 'status': 'unchanged' if sha(path) == saved['sha256'] else 'kept with your edits'}
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name('~new-' + path.name)
        writer(temporary)
        status = 'created'
        try:
            if path.is_file():
                self._archive(path)
                status = 'updated'
            temporary.replace(path)
        except PermissionError:
            path = path.with_name(path.stem + ' (new ' + self.stamp + ')' + path.suffix)
            temporary.replace(path)
            return {'path': str(path), 'status': 'saved beside the open file; close it and run again'}
        self.known[name] = {'basis': basis, 'sha256': sha(path)}
        return {'path': str(path), 'status': status}

    def retire(self, prefix):
        """Packages whose category no longer exists move to Archive."""
        for name in [n for n in self.known if n.startswith(prefix) and n not in self.touched]:
            path = self.root / name
            try:
                if path.is_file():
                    self._archive(path)
                self.known.pop(name)
            except PermissionError:
                pass

    def close(self):
        temporary = self.index.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.known, ensure_ascii=False, indent=1), encoding='utf-8')
        temporary.replace(self.index)


def render(cfg, view, *, mode='review', internal=None):
    """`internal` is the whole-project view; a scoped run refreshes only its own packages."""
    if mode not in ('review', 'issue'):
        raise ValueError('Unknown procurement delivery mode')
    if mode == 'issue' and issue_blockers(view):
        raise ValueError('Unresolved selected scope cannot be rendered FOR ISSUE')
    outputs = _Outputs(cfg['output_directory'])
    top, label = ('Packages', DRAFT) if mode == 'review' else ('For Issue', ISSUE)
    code = sha(Path(__file__))
    deliveries = []
    groups = {}
    for item in view['items']:
        groups.setdefault(item['category'], []).append(item)
    for category, group in groups.items():
        name = folder_name(category)
        basis = key([category_fingerprint(view, category), label, code])
        folder = Path(top) / name
        files = [outputs.write(folder / (name + ' - Technical Schedule.xlsx'), basis, lambda p: supplier_workbook(view, category, group, p, label)),
                 outputs.write(folder / (name + ' - Specification.docx'), basis, lambda p: supplier_document(view, category, group, p, label))]
        deliveries.append({'category': category, 'name': name, 'mode': mode, 'lines': len(group), 'xlsx': files[0]['path'], 'docx': files[1]['path'],
                           'status': files[0]['status'] if files[0]['status'] == files[1]['status'] else files[0]['status'] + ' / ' + files[1]['status'],
                           'reused': all(f['status'] in ('unchanged', 'kept with your edits') for f in files)})
    review = None
    if mode == 'review':
        full = internal or view
        decisions = [[d['field'], d['created_at'], d['validity']] for i in full['items'] + full['excluded'] for d in i['decisions']]
        basis = key([full['fingerprint'], full['coverage'], full['sections'], decisions, [i['id'] for i in full['excluded']], full['quantity_checks'], code])
        review = outputs.write(Path('Internal Review.xlsx'), basis, lambda p: internal_workbook(full, p))
        if full is view or full['fingerprint'] == view['fingerprint']:
            outputs.retire(top + '/')
    outputs.close()
    return {'deliveries': deliveries, 'internal_review': review['path'] if review else None, 'folder': str(outputs.root)}
