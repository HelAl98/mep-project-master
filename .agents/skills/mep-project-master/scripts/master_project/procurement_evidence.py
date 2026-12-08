"""Turn one project file into stored evidence: item rows, specification clauses, drawing tags.

Only useful facts are stored. Every sheet, table or page that was not understood is
returned in the package's `coverage`, so nothing is silently ignored.
"""
import csv
import importlib.util
import io
from pathlib import Path
import re
import sys

from .common import key, sha
from . import catalog, spec_sections, tables

UNSUPPORTED = {
    '.dwg': 'AutoCAD DWG is not read directly. Export a PDF (or ASCII DXF) of this drawing.',
    '.xls': 'Old Excel format and Excel could not open it here. Save it as .xlsx.', '.xlsb': 'Binary Excel format and Excel could not open it here. Save it as .xlsx.',
    '.doc': 'Old Word format and Word could not open it here. Save it as .docx.', '.rtf': 'Word could not open it here. Save it as .docx.', '.rvt': 'Revit model is not read. Export schedules/drawings.',
    '.zip': 'Archive. Extract it inside the project folder.', '.rar': 'Archive. Extract it inside the project folder.',
    '.jpg': 'Image. Text inside images is not read.', '.jpeg': 'Image. Text inside images is not read.', '.png': 'Image. Text inside images is not read.',
    '.bmp': 'Image. Text inside images is not read.', '.tif': 'Image. Text inside images is not read.',
}
_ROLE = [
    ('specification', r'\bspecs?\b|specifications?\b|technical requirements|مواصفات|اشتراطات'),
    ('electrical', r'control (?:and|&) monitoring|\belectrical\b|\belectric\b|\belec\b|\bmcc\b|load (?:list|schedule)|single line|panel ?board|low current|\belv\b|fire alarm|كهرب|تيار خفيف'),
    ('bms', r'\bbms\b|\bbas\b|building management|\bddc\b|(?:i/?o|points?) (?:list|schedule)|\bcontrols\b|control (?:system|schedule|points?|diagram)|تحكم'),
    ('boq', r'\bboq\b|\bb o q\b|bills? of quantit|quantit(?:y|ies)|مقايس|كميات'),
    ('schedule', r'\bschedules?\b|equipment list|جدول|جداول'),
    ('drawing', r'\bdrawings?\b|\bdwgs?\b|\bplans?\b|\blayouts?\b|\brisers?\b|schematics?|مخطط|رسم|رسومات|لوح'),
    ('datasheet', r'data ?sheets?|catalog(?:ue)?s?\b|كتالوج'),
]


def helper(skills, name, script):
    path = Path(skills) / name / 'scripts' / script
    module_name = '_master_procurement_' + key(str(path))[:12]
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _role(label):
    text = re.sub(r'[_.\-]+', ' ', str(label)).casefold()
    return next((role for role, pattern in _ROLE if re.search(pattern, text)), None)


def role_for(file):
    """The file's own name decides first, then registered metadata, then its folder."""
    name = Path(file['filename'])
    found = _role(name.stem)
    above = [p for p in reversed(Path(str(file.get('relative_path', ''))).parts[:-1])]
    if found in (None, 'boq', 'schedule') and name.suffix.lower() not in ('.dwg', '.dxf'):
        # "ELECTRIC/BOQ/BOQ.xls" is an electrical BOQ, whatever the file itself is called.
        for label in above:
            if _role(label) in ('electrical', 'bms') and not re.search(r'mech|hvac|plumb|\bmep\b|fire', label, re.I):
                return _role(label)
    if found:
        return found
    if name.suffix.lower() in ('.dwg', '.dxf'):
        return 'drawing'
    meta = file.get('metadata') or {}
    for label in [' '.join(str(meta.get(k) or '') for k in ('document_type', 'discipline'))] + above:
        found = _role(label)
        if found:
            return found
    return 'unclassified'


def sheet_role(name):
    """An electrical or BMS sheet inside a mixed workbook."""
    found = _role(name)
    return found if found in ('electrical', 'bms') else None


# ---------------------------------------------------------------- readers

def _read_csv(path):
    data = path.read_bytes()
    for encoding in ('utf-8-sig', 'cp1256'):
        try:
            return list(csv.reader(io.StringIO(data.decode(encoding), newline='')))
        except UnicodeDecodeError:
            continue
    raise ValueError('CSV text encoding not recognized')


def _pdf(path, role):
    """[(page, lines, tables, note)] without storing words, boxes or duplicate text."""
    import pdfplumber
    from pypdf import PdfReader
    if PdfReader(str(path)).is_encrypted:
        raise ValueError('Encrypted PDF; provide an unlocked copy')
    pages = []
    with pdfplumber.open(path) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            lines = [t for t in (page.extract_text() or '').splitlines() if t.strip()]
            found, note = [], None
            graphics = len(page.lines) + len(page.rects) + len(page.curves)
            if not lines:
                note = 'scanned' if page.images else 'blank'
            elif role != 'specification':
                if graphics > 4000:
                    note = 'dense'
                elif graphics >= 4:
                    found = [t for t in page.extract_tables() if len(t) >= 2 and len(t[0]) >= 2]
                if not found and role in ('boq', 'schedule', 'electrical', 'bms') and graphics <= 4000:
                    found = [t for t in page.extract_tables({'vertical_strategy': 'text', 'horizontal_strategy': 'text'}) if len(t) >= 3 and len(t[0]) >= 3]
                    found = [t for t in found if tables.find_header(t, {}, 0, 40)]
            pages.append((number, lines, found, note))
            page.close()
    return pages


class _Numbers:
    """The clause numbers Word shows but does not store as text."""
    def __init__(self, document):
        from docx.oxml.ns import qn
        self.qn, self.levels, self.counts, self.maps = qn, {}, {}, {}
        try:
            root = document.part.numbering_part.element
        except (KeyError, NotImplementedError):
            return
        abstract = {}
        for node in root.findall(qn('w:abstractNum')):
            abstract[node.get(qn('w:abstractNumId'))] = {int(l.get(qn('w:ilvl'))): (
                *(getattr(l.find(qn(t)), 'attrib', {}).get(qn('w:val')) for t in ('w:numFmt', 'w:lvlText', 'w:start')),) for l in node.findall(qn('w:lvl'))}
        for node in root.findall(qn('w:num')):
            identity = node.find(qn('w:abstractNumId')).get(qn('w:val'))
            self.maps[node.get(qn('w:numId'))] = identity
            self.levels[identity] = abstract.get(identity, {})

    @staticmethod
    def _show(n, form):
        if form in ('lowerLetter', 'upperLetter'):
            text = chr(97 + (n - 1) % 26) * ((n - 1) // 26 + 1)
            return text if form == 'lowerLetter' else text.upper()
        if form in ('lowerRoman', 'upperRoman'):
            text = ''
            for value, mark in ((100, 'c'), (90, 'xc'), (50, 'l'), (40, 'xl'), (10, 'x'), (9, 'ix'), (5, 'v'), (4, 'iv'), (1, 'i')):
                while n >= value:
                    text, n = text + mark, n - value
            return text if form == 'lowerRoman' else text.upper()
        return str(n)

    def __call__(self, paragraph):
        pr, style = paragraph._p.pPr, paragraph.style
        num = pr.numPr if pr is not None else None
        while num is None and style is not None:
            spr = style.element.pPr
            num = spr.numPr if spr is not None else None
            style = style.base_style
        if num is None or num.numId is None:
            return ''
        identity = self.maps.get(str(num.numId.val))
        level = num.ilvl.val if num.ilvl is not None else 0
        form, text, _ = self.levels.get(identity, {}).get(level, (None, None, None))
        if text is None or form == 'none':
            return ''
        if form == 'bullet':
            return '-'
        counts = self.counts.setdefault(identity, {})
        start = lambda l: int((self.levels[identity].get(l) or (0, 0, '1'))[2] or 1)
        counts[level] = counts.get(level, start(level) - 1) + 1
        for deeper in [l for l in counts if l > level]:
            counts.pop(deeper)
        return re.sub(r'%(\d)', lambda m: self._show(counts.get(int(m.group(1)) - 1, start(int(m.group(1)) - 1)),
                                                     (self.levels[identity].get(int(m.group(1)) - 1) or ('decimal',))[0]), text).strip()


def _table_lines(table, number):
    """A table inside a specification: rows stay readable; a layout table is ordinary text."""
    result = []
    for row in table:
        cells = []
        for cell in row:
            text = re.sub(r'\s+', ' ', cell).strip()
            if text and (not cells or cells[-1] != text):
                cells.append(text)
        if len(cells) == 1:
            result += [{'text': t.strip(), 'paragraph': number, 'level': None} for t in next(c for c in row if c.strip()).splitlines() if t.strip()]
        elif cells:
            result.append({'text': '| ' + ' | '.join(cells), 'paragraph': number, 'level': None, 'table': True})
    return result


def _docx(path):
    """Paragraphs and tables in reading order."""
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    document = Document(path)
    numbers = _Numbers(document)
    lines, found, number = [], [], 0
    for child in document.element.body.iterchildren():
        if child.tag.endswith('}p'):
            number += 1
            paragraph = Paragraph(child, document)
            if paragraph.text.strip():
                style = paragraph.style.name if paragraph.style is not None else ''
                level = re.match(r'(?:Heading|Title)\s*(\d)?', style)
                label = numbers(paragraph)
                lines.append({'text': (label + ' ' if label else '') + paragraph.text.strip(), 'paragraph': number,
                              'level': int(level.group(1) or 1) if level else None})
        elif child.tag.endswith('}tbl'):
            table = Table(child, document)
            cells = [[cell.text for cell in row.cells] for row in table.rows]
            found.append(cells)
            lines += _table_lines(cells, number)
    return lines, found


_TAG_TEXT = re.compile(r'(?<![A-Z0-9])([A-Z]{1,8})(-|_| )?(\d{1,4}(?:[-/]\d{1,3})?[A-Z]?)(?![A-Z0-9])')


def tags_in(text):
    """Main-equipment tags written anywhere in a text."""
    result = {}
    for match in _TAG_TEXT.finditer(str(text).upper()):
        prefix = match.group(1)
        category = catalog.load()['prefixes'].get(prefix)
        if not category or (len(prefix) == 1 and match.group(2) != '-') or match.group(2) == ' ' and len(prefix) < 3:
            continue
        entry = catalog.category(category)
        if entry['kind'] == 'equipment' and (entry['cooling'] or entry['motor']):
            result.setdefault(catalog.canonical_tag(match.group(0)), match.group(0))
    return result


def package_for(file, path, skills, mappings=None, role=None, readable=None):
    """(evidence package with `coverage`, None) or (None, reported gap). `readable` is the converted copy of an old format."""
    core = helper(skills, 'etl-pipeline', 'mep_store.py')
    content = readable or path
    ext = content.suffix.lower()
    if ext not in ('.xlsx', '.xlsm', '.csv', '.pdf', '.docx', '.txt', '.md', '.dxf'):
        return None, {'code': 'UNSUPPORTED', 'message': UNSUPPORTED.get(ext, 'File type ' + (ext or '(none)') + ' is not read.')}
    metadata = {k: (file.get('metadata') or {}).get(k) for k in ('discipline', 'revision', 'drawing_number')}
    metadata['file_id'] = file['file_id']
    doc = core.document_info(path, metadata)
    role = role or role_for(file)
    mappings = mappings or {}
    records, issues, coverage = [], [], []

    def take(rows, name, *, page=None, carry=None, quiet=False, **layout):
        found, warnings, info = tables.extract(rows, name, page=page, carry=carry, explicit=mappings.get(name), **layout)
        special = sheet_role(name)
        if quiet and info['status'] == 'not_understood':
            return info
        for record in found:
            if special and record['kind'] == 'procurement_row':
                record['data']['role'] = special
        records.extend(found)
        issues.extend(warnings)
        header = info.pop('header')
        if info['status'] != 'empty':
            coverage.append(info)
        return {**info, 'header': header}

    if ext == '.csv':
        take(_read_csv(path), 'CSV')
    elif ext in ('.xlsx', '.xlsm'):
        import zipfile
        with zipfile.ZipFile(content) as archive:
            if sum(i.file_size for i in archive.infolist()) > 500000000:
                raise ValueError('Excel file is larger than the 500 MB uncompressed limit')
        for sheet in tables.read_workbook(content):
            if sheet['hidden'] and sheet['name'] not in mappings:
                coverage.append({'sheet': sheet['name'], 'status': 'hidden', 'items': 0})
                continue
            info = take(sheet['rows'], sheet['name'], merged=sheet['merged'], uncalculated=sheet['uncalculated'])
            if info['status'] == 'drawing_list':
                records.append({'kind': 'page', 'raw_text': '\n'.join(' | '.join(tables.text_of(v) for v in r if not tables.blank(v)) for r in sheet['rows'] if any(not tables.blank(v) for v in r)),
                                'source': {'method': 'master-page-text/1', 'sheet': sheet['name'], 'row': 1}, 'data': {}, 'review': {'status': 'unreviewed', 'issues': []}})
    elif ext == '.dxf':
        from .procurement_geometry import dxf_records
        records = dxf_records(path)
        tags = {}
        for record in records:
            if record['kind'] == 'cad_entity':
                tags.update(tags_in(record['data'].get('text') or ''))
        records += [_drawing_tag(t, None, 'DXF text') for t in tags.values()]
        coverage.append({'sheet': 'DXF model space', 'status': 'read', 'items': 0, 'tags': len(tags)})
    elif ext == '.pdf':
        pages = _pdf(path, role)
        by_note = {}
        for number, _, _, note in pages:
            if note:
                by_note.setdefault(note, []).append(number)
        if by_note.get('scanned'):
            issues.append({'code': 'SCANNED_PAGES', 'message': 'Scanned image pages were not read (no text in them): ' + _ranges(by_note['scanned'])})
        carry, rows_found, failed = None, 0, []
        for number, _, found, _ in pages:
            for index, table in enumerate(found, 1):
                info = take(table, 'page ' + str(number) + ' table ' + str(index), page=number, carry=carry, quiet=True)
                if info['status'] == 'read':
                    rows_found += info['items']
                    carry = info['header'] or carry
                elif len(table) >= 4 and len(table[0]) >= 3:
                    failed.append(number)
        is_spec = role == 'specification' or (role in ('unclassified', 'datasheet') and sum(
            bool(spec_sections.SECTION.match(t) or spec_sections.PART.match(t)) for _, lines, _, _ in pages for t in lines) >= 2)
        if is_spec:
            clauses = spec_sections.parse(spec_sections.pdf_lines([(n, lines) for n, lines, _, _ in pages]), path.stem)
            records += clauses
            coverage.append({'sheet': 'specification text', 'status': 'read' if clauses else 'not_understood', 'items': 0,
                             'clauses': len(clauses), 'sections': len({(c['source']['spec_section'], c['data']['section_title']) for c in clauses})})
        else:
            for number, lines, _, _ in pages:
                if lines:
                    records.append({'kind': 'page', 'raw_text': '\n'.join(lines), 'source': {'method': 'master-page-text/1', 'pdf_page': number},
                                    'data': {}, 'review': {'status': 'unreviewed', 'issues': []}})
            if role in ('drawing', 'schedule', 'unclassified'):
                seen = {}
                for number, lines, _, _ in pages:
                    for tag, written in tags_in('\n'.join(lines)).items():
                        seen.setdefault(tag, (written, number))
                records += [_drawing_tag(written, number, 'PDF text') for written, number in seen.values()]
            if failed and role in ('boq', 'schedule', 'electrical', 'bms'):
                issues.append({'code': 'TABLE_NOT_UNDERSTOOD', 'message': 'Tables found but their headings were not understood on page(s) ' + _ranges(failed)})
            if not rows_found:
                coverage.append({'sheet': 'all pages', 'status': 'text_only' if role in ('drawing', 'unclassified', 'datasheet') else 'not_understood', 'items': 0})
    else:
        if ext == '.docx':
            lines, found = _docx(content)
            for index, table in enumerate(found, 1):
                if role == 'specification':
                    # Criteria tables inside specifications name equipment types; only a real schedule lists items to buy.
                    head = tables.find_header([list(r) for r in table], {}, 0, 40)
                    if not head or not {'tag', 'quantity'} <= set(head.columns):
                        continue
                take(table, 'Word table ' + str(index), quiet=True)
        else:
            lines = [{'text': t.strip(), 'paragraph': n} for n, t in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), 1) if t.strip()]
        if role == 'specification' or any(spec_sections.SECTION.match(x['text']) for x in lines):
            clauses = spec_sections.parse(lines, path.stem)
            records += clauses
            if not clauses and lines:  # A cover or contents page.
                records.append({'kind': 'page', 'raw_text': '\n'.join(x['text'] for x in lines), 'source': {'method': 'master-page-text/1', 'paragraph': 1, 'page_basis': 'Whole document text'},
                                'data': {}, 'review': {'status': 'unreviewed', 'issues': []}})
            coverage.append({'sheet': 'specification text', 'status': 'read' if clauses else 'text_only', 'items': 0, 'clauses': len(clauses),
                             'sections': len({(c['source']['spec_section'], c['data']['section_title']) for c in clauses})})
        elif lines:
            records.append({'kind': 'page', 'raw_text': '\n'.join(x['text'] for x in lines),
                            'source': {'method': 'master-page-text/1', 'paragraph': 1, 'page_basis': 'Whole document text'},
                            'data': {}, 'review': {'status': 'unreviewed', 'issues': []}})
            if not any(c['status'] == 'read' for c in coverage):
                coverage.append({'sheet': 'document text', 'status': 'text_only', 'items': 0})
    if sha(path) != doc['sha256']:
        raise ValueError('Source changed during extraction')
    package = core.validate_package({'schema_version': core.SCHEMA, 'document': doc, 'records': records, 'issues': issues})
    package['coverage'] = coverage
    return package, None


def _drawing_tag(tag, page, method):
    return {'kind': 'drawing_tag', 'raw_text': tag, 'source': {'method': 'master-tag-text/1; ' + method, 'pdf_page': page},
            'data': {'tag': tag}, 'review': {'status': 'unreviewed', 'issues': []}}


def _ranges(numbers):
    result, numbers = [], sorted(set(numbers))
    for n in numbers:
        if result and n == result[-1][1] + 1:
            result[-1][1] = n
        else:
            result.append([n, n])
    return ', '.join(str(a) if a == b else f'{a}-{b}' for a, b in result[:12]) + (' ...' if len(result) > 12 else '')
