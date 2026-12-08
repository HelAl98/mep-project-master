"""Split a project specification into sections, articles and clauses, then choose what belongs to an equipment category.

The unit of selection is the whole section (or article in a mixed section) plus the general
sections, not only the sentences that happen to name the equipment. Wording is never edited.
"""
from collections import Counter
from functools import lru_cache
import re

from . import catalog

METHOD = 'master-spec-clauses/2'
_DISCIPLINE = {'electrical': r'\belec|low current|control (?:and|&) monitoring|كهرب', 'hvac': r'hvac|air[- ]?condition|ventilat|تكييف|تهوي', 'plumbing': r'plumb|sanitary|صحي|سباك',
               'fire': r'\bfire\b|حريق', 'medical_gas': r'medical ?gas|\bmed\.? gas|غازات'}
_GROUPS = {'Air Conditioning': 'hvac', 'Air Handling': 'hvac', 'Chilled Water Plant': 'hvac', 'Ventilation': 'hvac', 'Air Distribution': 'hvac',
           'Plumbing': 'plumbing', 'Fire Fighting': 'fire', 'Medical Gas': 'medical_gas'}
SECTION = re.compile(r'^\s*SECTION\s*(?:NO\.?|NUMBER)?\s*[:#\-–—]*\s*(\d{2}[ .\-]?\d{2}[ .\-]?\d{2}(?:\.\d{1,2})?|\d{5})(?!\d)\s*[:\-–—.]*\s*(.*)$', re.I)
CHAPTER = re.compile(r'^\s*(?:SECTION|CHAPTER|DIVISION|Section|Chapter|القسم|الباب|الفصل)\s+([A-Z]?-?\d{1,3}(?:\.\d+)*|[IVX]+|[ء-ي]{3,10})\s*(?:[:\-–—.]\s*|\s+|$)(.{0,90})$')
PART = re.compile(r'^\s*PART\s+(\d|I{1,3}|ONE|TWO|THREE)\b\s*[-–—:.]?\s*(.*)$', re.I)
ARTICLE = re.compile(r'^\s*(\d{1,2}(?:\.\d{1,2}){1,3})\.?\s+(\S.*)$')
NUMBERED = re.compile(r'^\s*(\d{1,2})[.)\-]?\s+([^\d\W].*)$')
LETTER = re.compile(r'^\s*([A-Z])[.)]\s+\S')
SUB = re.compile(r'^\s*(?:\d{1,2}[.)]|\(?[a-z]{1,4}[.)]|[•▪●○\-–*])\s+\S')
END = re.compile(r'^\s*END OF (?:SECTION|DOCUMENT)\b', re.I)
PAGE_NUMBER = re.compile(r'^\s*(?:page\s*)?[-–]?\s*(?:\d{2}\s?\d{2}\s?\d{2}\s*[-–/]\s*)?\d{1,4}\s*(?:of\s+\d+|/\s*\d+)?\s*[-–]?\s*$', re.I)
SMALL = {'and', 'for', 'of', 'the', 'in', 'to', 'with', 'or', 'a', 'shall', 'is', 'are'}


def _title(text):
    text = re.sub(r'\s*(?:\.{3,}|…)\s*\d*\s*$', '', text or '')
    text = re.sub(r'\s+(?:page\s+)?\d{1,4}\s*$', '', text, flags=re.I)
    return re.sub(r'\s+', ' ', text).strip(' -–—:.')


def _caps(text):
    letters = re.findall(r'[A-Za-z]', text)
    return len(letters) >= 4 and text.upper() == text and len(text) <= 90


def running_lines(pages):
    """Header/footer lines repeated over pages, digits ignored."""
    counts = Counter()
    for lines in pages:
        for text in set(_mask(t) for t in lines[:3] + lines[-3:]):
            counts[text] += 1
    return {t for t, n in counts.items() if t and n >= 3}


def _mask(text):
    return re.sub(r'\d+', '#', text.casefold()).strip()


def _contents_page(lines):
    leaders = sum(bool(re.search(r'\.{4,}\s*\d*\s*$|…\s*\d+\s*$', t)) for t in lines)
    sections = {m.group(1) for t in lines for m in [SECTION.match(t) or re.match(r'^\s*(\d{2} ?\d{2} ?\d{2})\s+[A-Z]', t)] if m}
    return leaders >= 3 or len(sections) >= 4


def pdf_lines(pages):
    """pages: [(number, [text line])]. Returns lines ready for parse(), without page furniture."""
    furniture = running_lines([lines for _, lines in pages]) if len(pages) > 2 else set()
    result = []
    for number, lines in pages:
        if _contents_page(lines):
            continue
        for position, text in enumerate(lines):
            edge = position < 3 or position >= len(lines) - 3
            structural = SECTION.match(text) or PART.match(text) or ARTICLE.match(text) or LETTER.match(text) or END.match(text)
            if edge and (PAGE_NUMBER.match(text) or (_mask(text) in furniture and not structural)):
                continue
            result.append({'text': text.strip(), 'page': number})
    return result


def _of(text):
    text = re.sub(r'[_.]+', ' ', str(text or ''))
    if re.search(r'\bmechanical\b|\bmep\b|ميكانيك', text, re.I):
        return None
    found = [name for name, pattern in _DISCIPLINE.items() if re.search(pattern, text, re.I)]
    return found[0] if len(found) == 1 else None


@lru_cache(maxsize=4096)
def discipline(file, title=None):
    """hvac / plumbing / fire / medical_gas / electrical from the folder, file or general-section title; None when not said."""
    for label in reversed(re.split(r'[\\/]', file or '')):
        if _of(label):
            return _of(label)
    return _of(title) if title and re.search(r'general|provisions|common', title, re.I) else None


def wanted_disciplines(category, files):
    """Disciplines whose specifications may apply; None means any mechanical one."""
    own = _GROUPS.get(catalog.category(category)['group'])
    if own:
        return {own}
    return ({discipline(f) for f in files} - {None, 'electrical'}) or None if all(discipline(f) for f in files) else None


def _is_section(lines, index, match):
    text, rest = lines[index]['text'].strip(), match.group(2).strip()
    first = rest.split(' ')[0] if rest else ''
    if first and (first[0].islower() or first.casefold().strip(',;') in SMALL) or len(text) > 120:
        return False
    if text.startswith('SECTION'):
        return True
    if rest.endswith('.'):
        return False
    return any(PART.match(x['text']) or re.match(r'^\s*1\.0?1\s', x['text']) for x in lines[index + 1:index + 9])


def parse(lines, fallback_title):
    """Records for one document. Lines before the first heading belong to the document title."""
    csi = [i for i, x in enumerate(lines) for m in [SECTION.match(x['text'])] if m and _is_section(lines, i, m)]
    starts = set(csi)
    named = re.match(r'^\s*(\d{5}|\d{2}[ .\-]?\d{2}[ .\-]?\d{2})(?!\d)\s*[\-–_ ]*(.*)$', fallback_title)
    state = {'section': None, 'title': _title(re.sub(r'[_\-]+', ' ', fallback_title)), 'part': None, 'article': None, 'article_title': None}
    if not csi and named:
        # One file per section ("15241.doc") whose own heading is damaged: the file name is the section number.
        first = next((i for i, x in enumerate(lines[:12]) if PART.match(x['text']) or ARTICLE.match(x['text'])), 0)
        number = re.sub(r'\D', '', named.group(1))
        words = [x['text'].strip() for x in lines[:first] if number not in re.sub(r'\D', '', x['text'])]
        state.update(section=number if len(number) == 5 else ' '.join((number[:2], number[2:4], number[4:])), title=_title(' '.join(words)) or _title(named.group(2)) or state['title'])
        lines = lines[first:]
    generic = not csi and not named
    clauses = []
    current = None
    order = 0
    skip = set()

    def begin(label, text, line):
        nonlocal current, order
        order += 1
        name = '.'.join(p for p in (state['article'], label) if p) if label and not re.match(r'^\d+\.\d', label) else label or state['article']
        current = {**state, 'clause': name, 'lines': [text], 'page': line.get('page'), 'paragraph': line.get('paragraph'), 'order': order}
        clauses.append(current)

    for index, line in enumerate(lines):
        text = line['text'].strip()
        if index in skip or not text:
            continue
        if line.get('table'):
            if current is None:
                begin(None, text, line)
            else:
                current['lines'].append(text)
            continue
        text = re.sub(r'^(\d{1,2})\s+\.(\d)', r'\1.\2', text)
        match = SECTION.match(text)
        if index in starts:
            number = re.sub(r'\D', '', match.group(1))
            shown = ' '.join((number[:2], number[2:4], number[4:6])) if len(number) >= 6 else number
            title = _title(match.group(2))
            if not title:
                for step in range(1, 4):
                    if index + step >= len(lines):
                        break
                    following = lines[index + step]['text'].strip()
                    if not following:
                        continue
                    if PART.match(following) or ARTICLE.match(following) or LETTER.match(following) or len(following) >= 90 or title and not _caps(following):
                        break
                    title = _title((title + ' ' if title else '') + following)
                    skip.add(index + step)
            if shown == state['section']:
                if title and not state['title']:
                    state['title'] = title
                continue
            state.update(section=shown, title=title, part=None, article=None, article_title=None)
            current = None
            continue
        if END.match(text):
            current = None
            continue
        part = PART.match(text)
        if part and len(text) < 60:
            state.update(part=part.group(1), article=None, article_title=None)
            current = None
            continue
        level = line.get('level')
        if generic:
            chapter = CHAPTER.match(text)
            numbered = NUMBERED.match(text)
            heading = None
            coded = re.match(r'^\s*(\d{5}|\d{2} \d{2} \d{2})\s+([A-Z].{3,80})$', text)
            if coded and not coded.group(2).rstrip().endswith('.'):
                state.update(section=coded.group(1), title=_title(coded.group(2)), part=None, article=None, article_title=None)
                current = None
                continue
            if chapter and len(text) < 100 and not text.endswith('.'):
                heading = (chapter.group(1), _title(chapter.group(2)))
            elif level == 1:
                heading = (numbered.group(1) if numbered else None, _title(numbered.group(2) if numbered else text))
            elif numbered and len(text) <= 80 and (_caps(numbered.group(2)) or (catalog.title_categories(numbered.group(2)) and len(text.split()) <= 7 and not text.endswith('.'))):
                heading = (numbered.group(1), _title(numbered.group(2)))
            elif _caps(text) and (about(None, text)[0] or about(None, text)[1]):
                heading = (None, _title(text))
            elif re.search(r'[ء-ي]', text) and len(text.split()) <= 7 and not text.endswith('.') and (about(None, text)[0] or about(None, text)[1]):
                heading = (None, _title(text))
            if heading:
                state.update(section=heading[0], title=heading[1] or text, part=None, article=None, article_title=None)
                current = None
                continue
        article = ARTICLE.match(text)
        if article:
            rest = article.group(2).strip()
            if level or _caps(rest) or (len(rest.split()) <= 7 and not rest.endswith(('.', ';', ','))):
                state.update(article=article.group(1), article_title=_title(rest))
                current = None
            else:
                state.update(article=None, article_title=state['article_title'])
                begin(article.group(1), text, line)
            continue
        if level or (_caps(text) and (line.get('paragraph') or generic) and not LETTER.match(text)):
            state.update(article=None, article_title=_title(text))
            current = None
            continue
        letter = LETTER.match(text)
        if letter:
            begin(letter.group(1), text, line)
        elif current is None or (line.get('paragraph') and not SUB.match(text)):
            begin(None, text, line)
        elif SUB.match(text) or current['lines'][-1].endswith(':'):
            current['lines'].append(text)
        else:
            current['lines'][-1] += ' ' + text
    records = []
    for clause in clauses:
        body = '\n'.join(clause['lines'])
        records.append({'kind': 'specification', 'raw_text': body,
                        'source': {'method': METHOD, 'pdf_page': clause['page'], 'paragraph': clause['paragraph'],
                                   'spec_section': clause['section'], 'clause': clause['clause'],
                                   'page_basis': None if clause['page'] else 'Page unavailable; native document paragraph'},
                        'data': {'section_title': clause['title'], 'part': clause['part'], 'article': clause['article'],
                                 'article_title': clause['article_title'], 'order': clause['order']},
                        'review': {'status': 'unreviewed', 'issues': []}})
    return records


# ---------------------------------------------------------------- selection

@lru_cache(maxsize=4096)
def about(section, title):
    """(equipment categories, general requirement ids) a section or article heading is about."""
    digits = re.sub(r'\D', '', section or '')
    title = title or ''
    number = digits if len(digits) >= 5 else ''
    starts = lambda codes: any(number.startswith(c) for c in codes) if number else False
    head = re.split(r'\b(?:for|of|serving)\b', title, maxsplit=1, flags=re.I)[0].strip() or title
    general = frozenset(g['id'] for g in catalog.load()['general_sections']
                        if starts(g['csi']) or any(p.search(title) for p in g['_titles']))
    by_number = {c['id'] for c in catalog.load()['categories'] if starts(c['csi'])}
    by_title = set()
    if re.search(r'insulation|عزل', head, re.I):
        by_title = {'insulation'}
    else:
        for piece in re.split(r'\s*(?:,|;|/|&|\band\b|\sو)\s*', head):
            found = catalog.classify(piece)
            if found not in ('other', 'non_mechanical'):
                by_title.add(found)
        if re.search(r'\bair handling\b', head, re.I):
            by_title.add('ahu')
        for entry in catalog.load()['categories']:
            if any(p.search(head) for p in entry['_titles']):
                by_title.add(entry['id'])
    if general and not by_number:
        by_title = set()
    if len(number) == 5 and by_title:
        by_number = set()  # Five-digit numbers changed meaning between editions; the title decides.
    return frozenset(by_number | by_title), general


def _divisions(category):
    return {c[:2] for c in catalog.category(category)['csi'] if len(c) != 5}


def applies_generally(section, general, category):
    entry = catalog.category(category)
    for item in catalog.load()['general_sections']:
        if item['id'] not in general:
            continue
        if item['applies'] == 'equipment' and entry['kind'] != 'equipment':
            continue
        if item['applies'] == 'motor' and not (entry['motor'] or entry['cooling']):
            continue
        digits = re.sub(r'\D', '', section or '')
        own = _divisions(category)
        if len(digits) == 6 and digits[:2] in ('21', '22', '23') and own and digits[:2] not in own:
            continue
        return True
    return False


def basis(clause, category, refs=(), disciplines=None):
    """Why a clause belongs to a category: 'section', 'article', 'general' or None. `refs` are section numbers printed in its BOQ lines."""
    section, title, article = clause['section'], clause['section_title'], clause['article_title']
    where = discipline(clause['file'], title)
    if where == 'electrical' or where and disciplines and where not in disciplines:
        return None
    number = re.sub(r'\D', '', section or '')
    if number and number in refs:
        return 'general' if about(section, title)[1] else 'section'
    cats, general = about(section, title)
    inner = about(None, article)[0] if article else frozenset()
    # "Air conditioning equipment" is a container: its articles say which equipment they are about.
    broad = len(re.sub(r'\D', '', section or '')) < 5 and re.search(r'\b(?:equipment|works?|systems|installations?)\b|أعمال|معدات', title or '', re.I)
    if broad and inner:
        return 'article' if category in inner else None
    if category in cats:
        return 'section' if len(cats) == 1 or not inner or category in inner else None
    if general and applies_generally(section, general, category):
        return 'general'
    if not cats and category in inner:
        return 'article'
    return None


def section_key(clause):
    return (clause['file'], clause['section'] or '', clause['section_title'] or '')


def matches(choice, clause):
    """Does a recorded include/exclude choice cover this clause?"""
    if choice.get('file') and choice['file'] != clause['file']:
        return False
    plain = lambda v: re.sub(r'[\W_]+', '', str(v or '').casefold())
    if choice.get('section') and plain(choice['section']) not in (plain(clause['section']), plain(clause['section_title'])):
        return False
    if choice.get('article') and plain(choice['article']) not in (plain(clause['article']), plain(clause['article_title'])):
        return False
    if choice.get('clause') and plain(choice['clause']) != plain(clause['clause']):
        return False
    if choice.get('text') and choice['text'] != clause['text']:
        return False
    return any(choice.get(k) for k in ('section', 'article', 'clause', 'text', 'file'))


def select(clauses, category, choices=(), refs=(), disciplines=None):
    """Ordered clauses for a category, each with the reason it was included."""
    result = []
    for clause in clauses:
        reason = basis(clause, category, refs, disciplines)
        for choice in choices:
            if choice.get('category') in (None, category) and matches(choice, clause):
                reason = None if choice['decision'] == 'exclude' else reason or 'user'
        if reason:
            result.append({**clause, 'basis': reason})
    rank = {'section': 0, 'article': 0, 'user': 0, 'general': 1}
    result.sort(key=lambda c: (rank[c['basis']], c['file'], c['order']))
    return result
