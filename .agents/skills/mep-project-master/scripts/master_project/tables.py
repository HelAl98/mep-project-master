"""Read BOQ and equipment-schedule tables the way people actually draw them.

Handles merged and multi-row headers, unit rows, several tables in one sheet,
BOQ headings/parent descriptions, sideways schedules and office-specific names.
Anything not understood is returned as an explicit issue, never dropped quietly.
"""
import json
import re

from . import catalog

LIMIT = 100000
TOTALS = re.compile(r'^\s*(?:sub[- ]?total|grand total|total|carried (?:forward|to)|brought forward|page total|summary|إجمالي|اجمالي|الإجمالي|الاجمالي|المجموع)\b', re.I)
IDENTITY = {'tag', 'description', 'item_type'}
PRICES = {'unit_rate', 'amount'}
MEDICAL_GAS = re.compile(r'medical gas|الغازات الطبي|غازات طبي', re.I)
SPEC_REF = re.compile(r'\(\s*(?:sec(?:tion)?\.?\s*)?(\d{5}|\d{2} ?\d{2} ?\d{2})\s*\)|\bsec(?:tion)?s?\.?\s*(?:no\.?\s*)?(\d{5}|\d{2} ?\d{2} ?\d{2})\b', re.I)
NOTE = re.compile(r'^\W*(?:notes?|n\.?b)\b|^\W*ملحوظ', re.I)
BLANK = (None, '', '-', '--', '–', 'N/A', 'n/a', 'NA')


def blank(value):
    return value is None or (isinstance(value, str) and value.strip() in ('', '-', '--', '–', 'N/A', 'n/a', 'NA'))


def text_of(value):
    return re.sub(r'\s+', ' ', str(value)).strip() if value is not None else ''


def _headerish(value):
    if not isinstance(value, str):
        return False
    text = text_of(value)
    return bool(text) and len(text) <= 80 and catalog.number(text)[0] is None and not catalog.looks_like_tag(text, strict=True)


def read_workbook(path):
    """Sheets with cached formula results, merged ranges and hidden state."""
    import warnings
    from openpyxl import load_workbook
    warnings.filterwarnings('ignore', module='openpyxl')
    values = load_workbook(path, data_only=True, keep_links=False)
    formulas = load_workbook(path, data_only=False, keep_links=False)
    sheets = []
    try:
        for ws in values.worksheets:
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            if len(rows) > LIMIT:
                raise ValueError('Table exceeds explicit 100000 row limit')
            pending = set()
            for r, row in enumerate(formulas[ws.title].iter_rows(values_only=True)):
                for c, value in enumerate(row):
                    if isinstance(value, str) and value.startswith('=') and (r >= len(rows) or c >= len(rows[r]) or rows[r][c] is None):
                        pending.add((r, c))
            sheets.append({'name': ws.title, 'rows': rows, 'hidden': ws.sheet_state != 'visible', 'uncalculated': pending,
                           'merged': [(m.min_row - 1, m.min_col - 1, m.max_row - 1, m.max_col - 1) for m in ws.merged_cells.ranges]})
    finally:
        values.close()
        formulas.close()
    return sheets


class Header:
    def __init__(self, start, end, texts, columns, units, score):
        self.start, self.end, self.texts, self.columns, self.units, self.score = start, end, texts, columns, units, score
        # columns: field -> column index; certainty already settled


def _combined(rows, fill, start, height):
    width = max(len(rows[r]) for r in range(start, start + height))
    result = []
    for c in range(width):
        pieces = []
        for r in range(start, start + height):
            value = fill.get((r, c))
            if value is None and c < len(rows[r]):
                value = rows[r][c]
            if blank(value) and r + 1 < start + height and any(c < len(rows[k]) and not blank(rows[k][c]) for k in range(r + 1, start + height)):
                # An unmerged group title written once above several sub-columns.
                left = c - 1
                while left >= 0 and left < len(rows[r]) and blank(rows[r][left]) and (r, left) not in fill:
                    left -= 1
                value = fill.get((r, left), rows[r][left] if 0 <= left < len(rows[r]) else None)
                if left >= 0 and all(left >= len(rows[k]) or blank(rows[k][left]) for k in range(r + 1, start + height)):
                    value = None
            piece = text_of(value)
            if piece and piece not in pieces:
                pieces.append(piece)
        result.append(' '.join(pieces))
    return result


def _ambiguous(word, values):
    """Settle a column called Unit / Type / Equipment / System / No. from what it contains."""
    sample = [text_of(v) for v in values if not blank(v)]
    if not sample:
        return None
    share = lambda test: sum(bool(test(v)) for v in sample) / len(sample)
    tokens = ' '.join(catalog.words(word))
    if share(lambda v: catalog.looks_like_tag(v, strict=True)) >= .5 or (
            tokens not in ('item', 'items', 'no', 'code', 'البند', 'بند', 'رقم') and share(catalog.looks_like_tag) >= .6):
        return 'tag'
    if share(catalog.quantity_unit) >= .6:
        return 'quantity_unit'
    numbers = [catalog.number(v)[0] for v in sample]
    if all(n is not None for n in numbers):
        if tokens in ('عدد',) or (tokens == 'no' and len(numbers) > 1 and numbers != sorted(set(numbers))):
            return 'quantity'
        return 'item_number'
    if tokens in ('system',):
        return 'service'
    if tokens in ('type', 'unit type', 'النوع', 'نوع'):
        return 'item_type' if share(lambda v: catalog.classify(v) != 'other') >= .5 else 'subtype'
    if tokens in ('equipment', 'equipments', 'name', 'item', 'items', 'البند', 'بند', 'المعدة', 'الجهاز') and \
            sum(len(v) for v in sample) / len(sample) > 5:
        return 'description'
    return 'item_number' if tokens in ('item', 'no', 'code', 'ref', 'id', 'رقم', 'رمز', 'كود', 'بند', 'reference', 'symbol') else None


def _columns(texts, data):
    """Map header texts to fields. data: following rows used to settle ambiguous names."""
    candidates = []
    for index, text in enumerate(texts):
        if not text:
            continue
        field, unit, certainty = catalog.resolve_header(text)
        if field == '?':
            field = _ambiguous(catalog.split_header(text)[0], [r[index] if index < len(r) else None for r in data])
            certainty = 2 if field else 0
        candidates.append([index, text, field, unit, certainty])
    best = {}
    for row in candidates:
        field = row[2]
        if not field:
            continue
        rank = (row[4], field == 'quantity' and 'total' in row[1].casefold(), -row[0])
        if field not in best or rank > best[field][0]:
            best[field] = (rank, row[0])
    columns, units, unknown = {}, {}, []
    for index, text, field, unit, certainty in candidates:
        if not field or best[field][1] != index:
            name = '_'.join(catalog.words(catalog.split_header(text)[0]))[:48]
            if not name or name in columns:
                name = (name or 'column') + '_' + str(index + 1)
            if not field:
                unknown.append(text)
            field = name
        columns[field] = index
        units[field] = unit
    # "Unit" beside a quantity is the unit of measure even before any value is written.
    return columns, units, unknown


def _score(columns):
    known = set(columns) & set(catalog.load()['fields'])
    return len(known) if known & IDENTITY else 0


def find_header(rows, fill, start, stop=None):
    """Best header beginning at or just after `start`, or None."""
    stop = min(len(rows), stop if stop is not None else len(rows))
    for i in range(start, stop):
        options = []
        for first in range(i, min(i + 3, stop)):
            cells = [v for v in rows[first] if not blank(v)]
            if len(cells) < 2 or sum(_headerish(v) for v in cells) / len(cells) < .7:
                if first == i:
                    break
                continue
            for height in (1, 2, 3):
                if first + height > len(rows):
                    break
                if height > 1:
                    sub = rows[first + height - 1]
                    live = [v for v in sub if not blank(v)]
                    if not live or not all(_headerish(v) for v in live):
                        break
                    top = _combined(rows, fill, first, height - 1)
                    ids = [c for c, t in enumerate(top) if t and catalog.resolve_header(t)[0] in IDENTITY]
                    if any(c < len(sub) and not blank(sub[c]) for c in ids):
                        break
                texts = _combined(rows, fill, first, height)
                columns, units, _ = _columns(texts, rows[first + height:first + height + 25])
                options.append((_score(columns), height, -first, Header(first, first + height, texts, columns, units, _score(columns))))
        options = [o for o in options if o[0] >= 2]
        if options:
            return max(options, key=lambda o: o[:3])[3]
    return None


def _drawing_list(header, rows):
    names = ' | '.join(t.casefold() for t in header.texts)
    if re.search(r'drawing title|drawing name|(?:dwg|drawing)\.? (?:no|number|title)', names) and 'quantity' not in header.columns:
        return True
    if re.search(r'\bscale\b', names) and re.search(r'\brev|\bdoc|dwg|drawing|sheet', names):
        return True
    title = ' | '.join(text_of(v) for r in rows[:header.start] for v in r if isinstance(v, str))
    return bool(re.search(r'list of (?:drawings|dwgs)|(?:drawings?|dwg) (?:list|register|index)', title, re.I))


def _sibling(above, number):
    # Item 2 after item 1 is a new item; 1.1 or (a) below item 1 is a part of it.
    form = lambda t: re.sub(r'[A-Za-z]+', 'a', re.sub(r'\d+', '1', re.sub(r'[^\w.]', '', re.sub(r'\.0*$', '', t)).strip('.')))
    return bool(above and number) and form(above) == form(number)


def _transpose(rows):
    """A schedule whose parameters run down the side: tags across the top."""
    for r, row in enumerate(rows[:40]):
        tags = [c for c, v in enumerate(row) if c and catalog.looks_like_tag(v, strict=True)]
        if not tags:
            continue
        first = tags[0]
        labels = {}
        for k in range(r + 1, min(len(rows), r + 60)):
            side = [text_of(v) for v in rows[k][:first] if not blank(v)]
            if not side:
                if labels and all(blank(v) for v in rows[k]):
                    break
                continue
            text = side[-1]
            if len(side) > 1 and catalog.is_unit(side[-1]):
                text = ' '.join(side[:-1]) + ' (' + side[-1] + ')'
            elif len(side) > 1:
                text = ' '.join(side[-2:])
            labels[k] = text
        known = {catalog.resolve_header(t)[0] for t in labels.values()} - {None, '?'}
        if len(known) < 3:
            continue
        columns = [c for c in range(first, len(row)) if not blank(row[c])]
        header = ['Tag'] + list(labels.values())
        out = [header] + [[row[c]] + [rows[k][c] if c < len(rows[k]) else None for k in labels] for c in columns]
        title = next((text_of(v) for k in range(r - 1, -1, -1) for v in rows[k] if isinstance(v, str) and len(text_of(v)) > 3), '')
        return out, r, columns, title
    return None


def _letters(index):
    result = ''
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        result = chr(65 + rest) + result
    return result


def row_category(fields, context):
    get = lambda f: fields.get(f, {}).get('value')
    if MEDICAL_GAS.search(' | '.join(str(context.get(n) or '') for n in ('work', 'heading', 'title', 'parent'))):
        if 'non_mechanical' != catalog.classify(get('description')):
            return 'medical_gas', 'heading'
    complete = catalog.standalone(get('description'))
    above = [] if complete else [context.get(n) for n in ('sub', 'parent', 'heading')]
    if catalog.classify(get('description')) in ('pipe', 'duct', 'fitting', 'valve', 'tank') and any(catalog.classify(t) == 'insulation' for t in above):
        return 'insulation', 'heading'
    for text in (get('item_type'), get('description')):
        found = catalog.classify(text)
        if found not in ('other', 'non_mechanical'):
            return found, 'own'
    found = catalog.classify_tag(get('tag'))
    if found not in ('other', 'non_mechanical'):
        return found, 'tag'
    if catalog.classify(get('description')) == 'non_mechanical' or found == 'non_mechanical':
        return 'non_mechanical', 'own'
    for name in ('sub', 'parent', 'heading', 'title', 'sheet'):
        if complete and name in ('sub', 'parent'):
            continue
        found = catalog.classify(context.get(name))
        if found != 'other':
            return found, name
    return 'other', None


def extract(rows, sheet, *, merged=(), explicit=None, page=None, uncalculated=(), carry=None):
    """Return (records, issues, info). `carry` is the header of a table continued from the previous page."""
    explicit = explicit or {}
    rows = [list(r) for r in rows]
    if len(rows) > LIMIT:
        raise ValueError('Table exceeds explicit 100000 row limit')
    info = {'sheet': sheet, 'page': page, 'status': 'read', 'items': 0, 'headings': 0, 'unknown_columns': [], 'rows_without_item': 0, 'header': None}
    if not any(not blank(v) for r in rows for v in r):
        info['status'] = 'empty'
        return [], [], info
    fill = {}
    for r1, c1, r2, c2 in merged:
        if r1 < len(rows) and c1 < len(rows[r1]) and not blank(rows[r1][c1]):
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    fill[(r, c)] = rows[r1][c1]
    origin = None
    title = ''
    if explicit.get('header_row') or explicit.get('columns'):
        start = explicit.get('header_row', 1) - 1
        texts = [text_of(v) for v in rows[start]] if start < len(rows) else []
        columns, units, unknown = _columns(texts, rows[start + 1:start + 26])
        for original, field in explicit.get('columns', {}).items():
            if original in texts:
                index = texts.index(original)
                for name in [n for n, i in columns.items() if i == index or n == field]:
                    columns.pop(name), units.pop(name, None)
                columns[field] = index
                units[field] = catalog.split_header(original)[1]
        units.update(explicit.get('units', {}))
        header = Header(start, start + 1, texts, columns, units, len(columns))
    else:
        header = find_header(rows, fill, 0, 80)
        if header is None:
            sideways = _transpose(rows)
            if sideways:
                rows, tag_row, positions, title = sideways
                origin = (tag_row, positions)
                fill, uncalculated = {}, ()
                header = find_header(rows, fill, 0, 1)
        if header is None and carry is not None and len(carry.texts) == max(len(r) for r in rows):
            header = Header(0, 0, carry.texts, carry.columns, carry.units, carry.score)
    if header is None:
        info['status'] = 'not_understood'
        preview = [{'kind': 'table_row', 'raw_text': json.dumps([text_of(v) for v in r], ensure_ascii=False),
                    'source': {'method': 'master-procurement-mapping-preview/2', 'sheet': sheet, 'row': n, 'pdf_page': page},
                    'data': {}, 'review': {'status': 'unreviewed', 'issues': ['MAPPING_NEEDED']}}
                   for n, r in enumerate(rows[:15], 1) if any(not blank(v) for v in r)]
        return preview, [{'code': 'MAPPING_NEEDED', 'sheet': sheet, 'pdf_page': page,
                          'message': 'Table headings not recognized; nothing was taken from this table. First rows stored so a mapping can be configured.'}], info
    if _drawing_list(header, rows):
        info['status'] = 'drawing_list'
        return [], [], info
    info['header'] = header
    records, issues = [], []
    context = {'sheet': sheet, 'title': title, 'work': None, 'heading': None, 'parent': None, 'sub': None, 'spec_ref': None}

    numbers = {'parent': '', 'sub': ''}  # Item numbers of the lines above.

    def above(text, heading):
        """A line without a quantity: a heading, the full description of the lines below, or a short label."""
        info['headings'] += 1
        ref = SPEC_REF.search(text)
        if ref:
            context['spec_ref'] = re.sub(r'\D', '', ref.group(1) or ref.group(2))
        if heading:
            context.update(heading=text, parent=None, sub=None)
            if re.search(r'\bworks?\b|أعمال|اعمال', text, re.I):
                context['work'] = text
        elif NOTE.match(text):
            pass
        elif len(text) > 70 or catalog.standalone(text):
            context.update(parent=text, sub=None)
            numbers['parent'] = text_of(cell('item_number'))
        else:
            context['sub'] = re.sub(r'^[\s\-–—•*]+', '', text)
            numbers['sub'] = text_of(cell('item_number'))
    for r in range(header.start - 1, max(-1, header.start - 6), -1):
        live = [v for v in rows[r] if not blank(v)]
        if live and len(set(map(text_of, live))) == 1 and isinstance(live[0], str):
            context['title'] = text_of(live[0])
            break
    method = 'master-procurement-explicit-table/3' if explicit else 'master-procurement-recognized-header/3'
    index = header.end
    unknown = []
    uncounted = {}
    while index < len(rows):
        row = rows[index]
        number = index + 1
        live = [v for v in row if not blank(v)]
        if not live:
            index += 1
            continue
        # A second table further down the same sheet.
        if not explicit and index > header.end and len(live) >= 2 and all(_headerish(v) for v in live):
            again = find_header(rows, fill, index, index + 1)
            if again and again.start == index and again.score >= max(3, .6 * sum(bool(t) for t in again.texts)):
                header = again
                context.update(parent=None, sub=None)
                before = [v for v in rows[index - 1] if not blank(v)]
                if len(before) == 1:
                    context['title'] = text_of(before[0])
                index = header.end
                continue
        columns, units = header.columns, header.units

        def cell(field):
            position = columns.get(field)
            if position is None:
                return None
            value = row[position] if position < len(row) else None
            if blank(value) and field != 'quantity' and (index, position) in fill:
                value = fill[(index, position)]
            return None if blank(value) else value
        if len(live) == 1 and len([t for t in header.texts if t]) > 2 and isinstance(live[0], str) and not catalog.looks_like_tag(live[0])                 and len(text_of(live[0])) > 2 and not TOTALS.match(text_of(live[0])):
            text = text_of(live[0])
            above(text, columns.get('quantity') is None or text.isupper() or row.index(live[0]) != columns.get('description'))
            index += 1
            continue
        tag, description, quantity = cell('tag'), cell('description'), cell('quantity')
        label = text_of(description or live[0])
        if TOTALS.match(label) and not tag:
            index += 1
            continue
        position = columns.get('quantity')
        if position is not None and not tag and quantity is None and (index, position) not in uncalculated:
            # BOQ heading or the parent description of the lines below it.
            words = [text_of(v) for v in live if isinstance(v, str) and len(text_of(v)) > 2 and not catalog.quantity_unit(v)]
            if words:
                text = max(words, key=len)
                above(text, len(live) == 1 or text.isupper())
            index += 1
            continue
        if not (tag or description or cell('item_type')):
            info['rows_without_item'] += 1
            index += 1
            continue
        fields, warnings = {}, []
        for field, position in columns.items():
            if (index, position) in uncalculated:
                warnings.append('FORMULA_NOT_CALCULATED:' + field)
                continue
            value = cell(field)
            if value is None:
                continue
            if isinstance(value, str) and value.startswith('='):
                warnings.append('FORMULA_NOT_CALCULATED:' + field)
                continue
            if not isinstance(value, (str, int, float, bool)):
                value = str(value)
            if isinstance(value, str):
                value = text_of(value)
            fields[field] = {'value': value, 'unit': units.get(field), 'context': explicit.get('context')}
        for field, value in explicit.get('constants', {}).items():
            fields.setdefault(field, {'value': value, 'unit': None, 'context': 'explicit_mapping_constant'})
        for price in PRICES:
            fields.pop(price, None)  # Project prices never travel with procurement facts.
        complete = catalog.standalone(text_of(description))
        own_number = text_of(cell('item_number'))
        if complete or context['parent'] and _sibling(numbers['parent'], own_number):
            context.update(parent=None, sub=None)
        elif context['sub'] and _sibling(numbers['sub'], own_number):
            context['sub'] = None  # "a) For oxygen ... b) Bottle slide": a sibling, not a part.
        if context['parent']:
            mine, theirs = (catalog.category(catalog.classify(t)) for t in (text_of(description), context['parent']))
            if mine['id'] != theirs['id'] and 'other' not in (mine['id'], theirs['id']) and mine['kind'] == theirs['kind'] == 'equipment':
                context.update(parent=None, sub=None)
        ref = SPEC_REF.search(text_of(description)) if description else None
        place = {k: v for k, v in context.items() if v}
        if ref:
            place['spec_ref'] = re.sub(r'\D', '', ref.group(1) or ref.group(2))
        category, basis = row_category(fields, place)
        if description and not complete:
            own = re.sub(r'^[\s\-–—•*]+', '', text_of(description))
            label = place.get('sub') or (place[basis] if basis in ('heading', 'title') and not place.get('parent') and catalog.classify(description) == 'other' else None)
            if label or own != text_of(description):
                place['full_description'] = text_of(label) + ' — ' + own if label else own
        if 'capacity' in fields:
            settled = catalog.settle_capacity(category, fields['capacity'].get('unit') or catalog.number(fields['capacity']['value'])[1])
            if settled not in fields:
                fields[settled] = fields.pop('capacity')
        for field, fact in catalog.facts_in_text(place.get('full_description') or fields.get('description', {}).get('value'), category).items():
            if field not in fields:
                fields[field] = {'value': fact['value'], 'unit': fact['unit'], 'context': None, 'derived_from': 'description', 'excerpt': fact['excerpt']}
        for field, fact in (catalog.facts_in_parent(place.get('parent'), category) if not complete else {}).items():
            if field not in fields:
                fields[field] = {'value': fact['value'], 'unit': fact['unit'], 'context': None, 'derived_from': 'description', 'excerpt': fact['excerpt']}
        if 'quantity' in fields:
            written = fields['quantity']
            amount, inline = catalog.number(written['value'])
            written['unit'] = fields.get('quantity_unit', {}).get('value') or written.get('unit') or (inline if catalog.quantity_unit(inline) else None)
            if inline and amount is not None:
                written['value'] = int(amount) if amount.is_integer() else amount
            written['quantity_kind'] = 'written'
            written['count_basis'] = explicit.get('quantity_basis') or fields.get('scope', {}).get('value')
        source = {'method': method, 'sheet': sheet, 'row': number, 'pdf_page': page,
                  'field_columns': {f: header.texts[i] for f, i in columns.items() if f in fields},
                  'mapping_basis': 'explicit Main mapping' if explicit else 'recognized headings'}
        if origin:
            source.update(row=origin[0] + 1, cell=_letters(origin[1][index - 1]) + str(origin[0] + 1))
        raw = {header.texts[i] or 'column ' + str(i + 1): v if isinstance(v, (str, int, float, bool)) else str(v)
               for i, v in enumerate(row) if not blank(v) and i < len(header.texts)}
        tags = catalog.expand_tags(tag) if isinstance(tag, str) else [tag]
        for one in tags:
            copy = {f: dict(v) for f, v in fields.items()}
            notes = list(warnings)
            if len(tags) > 1:
                copy['tag'] = {**copy['tag'], 'value': one}
                amount = catalog.number(copy.get('quantity', {}).get('value'))[0]
                if amount is not None:
                    if amount in (1, len(tags)):
                        copy['quantity']['value'] = 1
                    else:
                        copy.pop('quantity')
                        notes.append('TAG_RANGE_QUANTITY_MISMATCH')
                place = {**place, 'tag_range': text_of(tag), 'tag_range_quantity': amount}
            records.append({'kind': 'procurement_row', 'raw_text': json.dumps(raw, ensure_ascii=False), 'source': dict(source),
                            'data': {'fields': copy, 'context': dict(place), 'category': category},
                            'review': {'status': 'unreviewed', 'issues': notes}})
            info['items'] += 1
        for note in warnings:
            uncounted.setdefault(note, []).append(number)
        index += 1
    _, _, unknown = _columns(header.texts, rows[header.end:header.end + 25])
    info['unknown_columns'] = unknown
    for note, places in uncounted.items():
        issues.append({'code': 'FORMULA_NOT_CALCULATED', 'sheet': sheet, 'message':
                       note.split(':')[1] + ' is an uncalculated formula in ' + str(len(places)) + ' row(s); open and save the file in Excel. Rows: ' +
                       ', '.join(map(str, places[:10]))})
    if any('TAG_RANGE_QUANTITY_MISMATCH' in r['review']['issues'] for r in records):
        issues.append({'code': 'TAG_RANGE_QUANTITY_MISMATCH', 'sheet': sheet, 'message': 'A tag range and its written quantity disagree: ' + '; '.join(
            sorted({r['data']['context']['tag_range'] + ' = ' + str(r['data']['context']['tag_range_quantity']) for r in records
                    if 'TAG_RANGE_QUANTITY_MISMATCH' in r['review']['issues']})[:10])})
    if not records:
        info['status'] = 'not_understood'
        issues.append({'code': 'NO_ITEM_ROWS', 'sheet': sheet, 'pdf_page': page, 'message': 'Headings were recognized but no item rows were found under them.'})
    return records, issues, info
