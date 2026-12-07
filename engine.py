"""VERA 2.0 rule-based extraction and dependency engine (pure functions, no I/O).

This is deliberately transparent and limited. It does NOT understand arbitrary
natural language. It finds numbers next to a small set of known words and
applies a few explicit rules about revision phrases.
"""
import re
from decimal import Decimal, InvalidOperation

NUM = r'(\d[\d,]*(?:\.\d+)?)'
PKG = r'(?:boxes|box|cartons?|packs?|packets?|crates?|cases?|bags?|sacks?)'
STRONG = re.compile(r"\b(make it|make that|change (?:it |that )?to|instead|i meant|i mean|update (?:it )?to|should be|replace(?:d)? (?:it )?with|no,? make)\b", re.I)
WEAK = re.compile(r"\b(actually|sorry|correction|correct that|wait|rather|oops)\b", re.I)
HEDGE = re.compile(r"\b(maybe|perhaps|about|around|approximately|approx|roughly|probably|not sure|unsure|i think)\b", re.I)
CUR_SYM = r'(?:₹|\$|€|£|rs\.?(?![a-z])|inr(?![a-z])|usd(?![a-z])|eur(?![a-z])|gbp(?![a-z])|rupees?(?![a-z]))'
P_CUR = re.compile(r'(?<![a-z])(' + CUR_SYM + r')\s*' + NUM + r'(?!\s*(?:/-)?\s*(?:total|in total|altogether|overall))', re.I)
P_CUR2 = re.compile(NUM + r'\s*(rupees?|rs\.?|inr|dollars?|usd|euros?|eur|pounds?|gbp)(?![a-z])', re.I)
P_PRICE = re.compile(r'\bprice\s*(?:is|of|=|:|to|should be|will be)?\s*' + NUM, re.I)
P_AT = re.compile(r'\bat\s+' + NUM + r'\s*(?:per|each|a\b|/)', re.I)
P_PKGQ = re.compile(r'(?<![\w.,])' + NUM + r'\s*(' + PKG + r')\b', re.I)
P_PER1 = re.compile(NUM + r'\s+([a-z]+)\s+(?:in|per|for)\s+(?:each|every|a|one|the)?\s*(' + PKG + r')\b', re.I)
P_PER2 = re.compile(NUM + r'\s+(?:per|in each|in every|in a|each)\s+(' + PKG + r')\b', re.I)
P_PER3 = re.compile(r'\b' + PKG + r'\s+of\s+' + NUM + r'(?:\s+([a-z]+))?', re.I)
P_PER4 = re.compile(r'(?:each|every)\s+' + PKG + r'\s+(?:has|have|contains?|holds?|carries)\s+' + NUM + r'(?:\s+([a-z]+))?', re.I)
P_BRACKET = re.compile(r'\[\s*([^\]]*?)\s*\]')
P_DATE = re.compile(r'\b(\d{4}-\d{2}-\d{2})\b')
P_DELIV = re.compile(r'\b(tomorrow|today|next (?:week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|(?:on|by|before) \d{1,2}(?:st|nd|rd|th)? [A-Za-z]+(?: \d{4})?)', re.I)
STOP = {'at', 'for', 'and', 'in', 'with', 'each', 'per', 'of', 'the', 'a', 'to'}

INPUTS = ['box_quantity', 'bottles_per_box', 'price_per_bottle']
CALC = ['total_bottles', 'total_amount']
ALL = INPUTS + CALC
DEPS = [('box_quantity', 'total_bottles'), ('bottles_per_box', 'total_bottles'),
        ('total_bottles', 'total_amount'), ('price_per_bottle', 'total_amount')]
CUR_MAP = {'₹': 'INR', 'rs': 'INR', 'inr': 'INR', 'rupee': 'INR', '$': 'USD', 'usd': 'USD', 'dollar': 'USD',
           '€': 'EUR', 'eur': 'EUR', 'euro': 'EUR', '£': 'GBP', 'gbp': 'GBP', 'pound': 'GBP'}
MAXV = Decimal('1000000000')


def to_dec(x):
    if x is None or x == '':
        return None
    if isinstance(x, Decimal):
        return x
    try:
        v = Decimal(str(x).replace(',', '').strip())
    except InvalidOperation:
        return None
    return v if v.is_finite() else None


def num(v):
    """Decimal -> JSON number (int when whole)."""
    if v is None:
        return None
    v = Decimal(v)
    q = v.quantize(Decimal('0.0001'))
    return int(q) if q == q.to_integral() else float(q)


def plural(u):
    return u + 'es' if u.endswith(('x', 's', 'ch', 'sh')) else u + 's'


def singular(w):
    w = w.lower()
    if w.endswith('xes'):
        return w[:-2]
    if w.endswith('s') and len(w) > 3:
        return w[:-1]
    return w


def currency_code(sym):
    s = sym.lower().rstrip('.')
    for k, v in CUR_MAP.items():
        if s.startswith(k):
            return v
    return None


def segments(text):
    out, start, n = [], 0, len(text)
    for i, c in enumerate(text):
        if c == ';' or (c in '.!?' and (i + 1 == n or text[i + 1].isspace())):
            out.append((start, i + 1))
            start = i + 1
    if start < n:
        out.append((start, n))
    res = []
    for s, e in out:
        raw = text[s:e]
        if not raw.strip():
            continue
        s += len(raw) - len(raw.lstrip())
        res.append({'index': len(res), 'start': s, 'end': e, 'text': text[s:e].strip()})
    return res


def _overlap(span, used):
    return any(span[0] < u[1] and u[0] < span[1] for u in used)


def _cand(value, sg, span, cue, cue_text, unc):
    return {'value': value, 'seg': sg['index'], 'span': span, 'cue': cue, 'cue_text': cue_text, 'uncertain': unc}


def find_candidates(transcript):
    segs = segments(transcript)
    cand = {k: [] for k in INPUTS}
    info = {'package': None, 'item': None, 'currency': None, 'delivery_hint': None, 'delivery_date': None}
    for sg in segs:
        t, base = sg['text'], sg['start']
        st, wk = STRONG.search(t), WEAK.search(t)
        cue = 'strong' if st else ('weak' if wk else None)
        cue_text = (st or wk).group(0) if cue else None
        hedge = bool(HEDGE.search(t))
        used = []

        def add(field, value, m, unc=False):
            sp = (base + m.start(), base + m.end())
            used.append(sp)
            cand[field].append(_cand(value, sg, sp, cue, cue_text, unc or hedge))

        for m in P_PER1.finditer(t):
            w = m.group(2).lower()
            if w not in STOP:
                info['item'] = info['item'] or singular(w)
            info['package'] = info['package'] or singular(m.group(3))
            add('bottles_per_box', to_dec(m.group(1)), m)
        for m in P_PER4.finditer(t):
            if not _overlap((base + m.start(), base + m.end()), used):
                if m.group(2) and m.group(2).lower() not in STOP:
                    info['item'] = info['item'] or singular(m.group(2))
                add('bottles_per_box', to_dec(m.group(1)), m)
        for m in P_PER3.finditer(t):
            if not _overlap((base + m.start(), base + m.end()), used):
                if m.group(2) and m.group(2).lower() not in STOP:
                    info['item'] = info['item'] or singular(m.group(2))
                add('bottles_per_box', to_dec(m.group(1)), m)
        for m in P_PER2.finditer(t):
            if not _overlap((base + m.start(), base + m.end()), used):
                add('bottles_per_box', to_dec(m.group(1)), m)
        for m in P_PKGQ.finditer(t):
            if not _overlap((base + m.start(), base + m.end()), used):
                info['package'] = info['package'] or singular(m.group(2))
                add('box_quantity', to_dec(m.group(1)), m)
        for m in P_CUR.finditer(t):
            info['currency'] = info['currency'] or currency_code(m.group(1))
            add('price_per_bottle', to_dec(m.group(2)), m)
        for m in P_CUR2.finditer(t):
            if not _overlap((base + m.start(), base + m.end()), used):
                info['currency'] = info['currency'] or currency_code(m.group(2))
                add('price_per_bottle', to_dec(m.group(1)), m)
        for m in P_PRICE.finditer(t):
            if not _overlap((base + m.start(), base + m.end()), used):
                add('price_per_bottle', to_dec(m.group(1)), m)
        for m in P_AT.finditer(t):
            if not _overlap((base + m.start(), base + m.end()), used):
                add('price_per_bottle', to_dec(m.group(1)), m)
        for m in P_BRACKET.finditer(t):
            k = m.group(1).lower()
            if not re.search(r'uncertain|unclear|unknown|inaudible|\?', k):
                continue
            if re.search(r'price|rate|cost', k):
                add('price_per_bottle', None, m, True)
            elif re.search(r'per box|each|bottle|item|unit|pack', k):
                add('bottles_per_box', None, m, True)
            elif re.search(r'box|quantity|qty|number', k):
                add('box_quantity', None, m, True)
        if re.search(r'price\s+(?:is\s+)?(?:unclear|unknown|not sure|uncertain)', t, re.I) and not cand['price_per_bottle']:
            cand['price_per_bottle'].append(_cand(None, sg, (base, base + len(t)), cue, cue_text, True))
        if re.search(r'\b(deliver|delivery|dispatch|ship)', t, re.I):
            d = P_DATE.search(t)
            if d:
                info['delivery_date'] = d.group(1)
            h = P_DELIV.search(t)
            if h and not info['delivery_hint']:
                info['delivery_hint'] = h.group(1)
    return segs, cand, info


def _effective_of(f):
    if f.get('corrected_value') is not None:
        return f['corrected_value']
    if f.get('revision_kind') == 'conflict':
        return None
    if f.get('revision_kind') == 'applied':
        return f['revised_value']
    return f['extracted_value']


def effective(f):
    return _effective_of(f)


def _blank():
    return {'extracted_value': None, 'revised_value': None, 'corrected_value': None, 'revision_kind': None,
            'status': 'missing', 'source_type': 'extracted', 'evidence': [], 'note': ''}


def resolve(cands):
    f = _blank()
    if not cands:
        f['note'] = 'No value was found in the transcript.'
        return f
    f['evidence'] = [{'segment': c['seg'], 'start': c['span'][0], 'end': c['span'][1]} for c in cands]
    vals = []
    for c in cands:
        if c['value'] is not None and c['value'] not in vals:
            vals.append(c['value'])
    anyunc = any(c['uncertain'] for c in cands)
    if not vals:
        f['status'] = 'uncertain'
        f['note'] = 'The transcript marks this value as unclear.'
        return f
    f['extracted_value'] = vals[0]
    if len(vals) == 1:
        if anyunc:
            f['status'] = 'uncertain'
            f['note'] = 'Marked unclear or hedged in the transcript.'
        else:
            f['status'] = 'verified'
            f['note'] = 'Single clear value found by rule.'
        if cands[-1]['value'] is None:
            f['status'] = 'uncertain'
        return f
    real = [c for c in cands if c['value'] is not None]
    last = real[-1]
    f['revised_value'] = last['value']
    if cands[-1]['value'] is None:
        f['status'] = 'uncertain'
        f['revision_kind'] = None
        f['revised_value'] = None
        f['extracted_value'] = vals[-1]
        f['note'] = 'Latest mention is unclear; earlier value kept only as a tentative value.'
    elif last['cue'] == 'strong' and not last['uncertain']:
        f['status'] = 'verified'
        f['revision_kind'] = 'applied'
        f['note'] = "Explicit revision phrase \"%s\" found: %s replaces %s." % (last['cue_text'], last['value'].normalize(), vals[0].normalize())
    else:
        f['status'] = 'conflicting'
        f['revision_kind'] = 'conflict'
        f['note'] = ('Two different values were heard%s. The rules cannot tell for sure whether the later one is a correction.'
                     % (' (later sentence starts with "%s")' % last['cue_text'] if last['cue_text'] else ''))
    return f


def apply_form(f, fv):
    if fv is None:
        return f
    eff = _effective_of(f)
    if f['status'] == 'missing' or (f['status'] == 'uncertain' and eff is None):
        f.update(extracted_value=fv, revised_value=None, revision_kind=None, status='verified',
                 source_type='manual', note='Entered in the form.')
    elif f['status'] == 'conflicting':
        if fv in (f['extracted_value'], f['revised_value']):
            f.update(corrected_value=fv, status='verified', source_type='manual',
                     note='Form value matches one of the two spoken values and resolves the conflict.')
        else:
            f['note'] += ' The form value %s differs from both.' % fv.normalize()
    elif eff is not None and eff != fv:
        f.update(extracted_value=eff, revised_value=fv, revision_kind='conflict', status='conflicting',
                 note='Transcript says %s but the form says %s.' % (eff.normalize(), fv.normalize()))
    return f


def extract(transcript, form=None):
    form = form or {}
    segs, cand, info = find_candidates(transcript or '')
    fields = {k: apply_form(resolve(cand[k]), to_dec(form.get(k))) for k in INPUTS}
    return {'segments': segs, 'fields': fields, 'info': info}


def compute(inp):
    """inp: name -> {'value': Decimal|None, 'status': str, 'options': [Decimal, Decimal] | None}.
    Uncertainty is propagated only along DEPS."""
    def calc(v):
        b, p, pr = v['box_quantity'], v['bottles_per_box'], v['price_per_bottle']
        tb = b * p if b is not None and p is not None else None
        ta = tb * pr if tb is not None and pr is not None else None
        return tb, ta
    vals = {k: inp[k]['value'] for k in INPUTS}
    tb, ta = calc(vals)
    ok = lambda k: inp[k]['status'] == 'verified'
    tb_st = 'calculated' if ok('box_quantity') and ok('bottles_per_box') else 'provisional'
    ta_st = 'calculated' if tb_st == 'calculated' and ok('price_per_bottle') else 'provisional'
    options = {'total_bottles': [], 'total_amount': []}
    conf = [k for k in INPUTS if inp[k]['status'] == 'conflicting' and inp[k].get('options')]
    if len(conf) == 1:
        k = conf[0]
        for o in inp[k]['options']:
            v2 = dict(vals)
            v2[k] = o
            b2, a2 = calc(v2)
            if k in ('box_quantity', 'bottles_per_box'):
                options['total_bottles'].append({'input': o, 'value': b2})
            options['total_amount'].append({'input': o, 'value': a2})
    return {'total_bottles': {'value': tb, 'status': tb_st, 'options': options['total_bottles']},
            'total_amount': {'value': ta, 'status': ta_st, 'options': options['total_amount']}}


def labels(pkg='box', item='bottle'):
    P, I = pkg.capitalize(), item.capitalize()
    return {'box_quantity': '%s Quantity' % P, 'bottles_per_box': '%s per %s' % (plural(I), P),
            'price_per_bottle': 'Price per %s' % I, 'total_bottles': 'Total %s' % plural(I),
            'total_amount': 'Total Transaction Amount'}


def formulas(pkg='box', item='bottle'):
    L = labels(pkg, item)
    return {'total_bottles': '%s = %s × %s' % (L['total_bottles'], L['box_quantity'], L['bottles_per_box']),
            'total_amount': '%s = %s × %s' % (L['total_amount'], L['total_bottles'], L['price_per_bottle'])}


def question_for(name, status, pkg='box', item='bottle'):
    L = labels(pkg, item)
    q = {'price_per_bottle': 'Could you confirm the price per %s?' % item,
         'box_quantity': 'Could you confirm the number of %s?' % plural(pkg),
         'bottles_per_box': 'How many %s are in each %s?' % (plural(item), pkg)}[name]
    if status == 'conflicting' and name == 'price_per_bottle':
        q = 'Two different prices were detected. Please confirm which price should be used.'
    elif status == 'conflicting':
        q = 'Two different values were detected for %s. Please confirm which one should be used.' % L[name].lower()
    reason = {'uncertain': 'The value is unclear or hedged, so anything calculated from it is provisional.',
              'conflicting': 'Two different values were detected and the rules cannot be sure which one is intended.',
              'missing': 'No value for this field was found.'}[status]
    return q, reason


def descendants(name, seen=None):
    seen = seen if seen is not None else []
    for s, t in DEPS:
        if s == name and t not in seen:
            seen.append(t)
            descendants(t, seen)
    return seen
