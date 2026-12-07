"""PROJECT VERA 2.0 - Flask backend (REST API + SQLite).

Run:  python app.py      then open http://127.0.0.1:5000
"""
import csv
import io
import json
import os
import secrets
import sqlite3
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from flask import Flask, Response, abort, g, jsonify, render_template, request, send_file, session

import engine as E
import stt

BASE = os.path.dirname(os.path.abspath(__file__))
ALLOWED_AUDIO = {'webm': 'EBML', 'ogg': 'OggS', 'oga': 'OggS', 'opus': 'OggS', 'wav': 'RIFF', 'mp3': 'MP3',
                 'm4a': 'ftyp', 'mp4': 'ftyp', 'aac': 'ADTS'}
MAX_AUDIO = 15 * 1024 * 1024
CURRENCIES = ['INR', 'USD', 'EUR', 'GBP']
STATUS_ORDER = ['verified', 'needs_clarification', 'provisional', 'draft']

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, password_hash TEXT);
CREATE TABLE IF NOT EXISTS transactions(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id),
 customer_name TEXT NOT NULL DEFAULT '', product_name TEXT NOT NULL DEFAULT '',
 package_unit TEXT NOT NULL DEFAULT 'box', item_unit TEXT NOT NULL DEFAULT 'bottle',
 currency TEXT NOT NULL DEFAULT 'INR', delivery_date TEXT NOT NULL DEFAULT '', instructions TEXT NOT NULL DEFAULT '',
 transcript TEXT NOT NULL DEFAULT '', transcript_method TEXT NOT NULL DEFAULT 'none', transcript_meta TEXT NOT NULL DEFAULT '{}',
 form_json TEXT NOT NULL DEFAULT '{}', transaction_date TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft',
 total_amount REAL, amount_state TEXT NOT NULL DEFAULT 'pending', saved INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recordings(
 id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
 audio_path TEXT NOT NULL, original_name TEXT, mime TEXT, size INTEGER, transcript TEXT, words_json TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS transaction_fields(
 id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
 field_name TEXT NOT NULL, extracted_value TEXT, revised_value TEXT, corrected_value TEXT, calculated_value TEXT,
 source_type TEXT NOT NULL, status TEXT NOT NULL, revision_kind TEXT, evidence_json TEXT NOT NULL DEFAULT '[]',
 note TEXT NOT NULL DEFAULT '', UNIQUE(transaction_id, field_name));
CREATE TABLE IF NOT EXISTS dependencies(
 id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
 source_field TEXT NOT NULL, target_field TEXT NOT NULL, relationship_type TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS verification_events(
 id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
 field_id INTEGER, field_name TEXT, previous_value TEXT, confirmed_value TEXT, event_type TEXT NOT NULL, detail TEXT, timestamp TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS clarifications(
 id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
 field_name TEXT NOT NULL, question TEXT NOT NULL, reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
 answer TEXT, created_at TEXT NOT NULL, answered_at TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""

DEMOS = {
    'main': ('Sharma Wholesale Traders (demo)', 'Packaged water bottles',
             'Deliver 20 boxes, 10 bottles in each box, at ₹50 per bottle. Actually, make it 25 boxes.'),
    'uncertain': ('Verma Stores (demo)', 'Packaged water bottles',
                  'Deliver 25 boxes, 10 bottles in each box, at [uncertain price] per bottle.'),
    'conflict': ('Gupta Distributors (demo)', 'Packaged water bottles',
                 'Deliver 25 boxes, 10 bottles in each box, at ₹50 per bottle. Actually, the price is ₹55 per bottle.'),
}


def now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def create_app(data_dir=None):
    app = Flask(__name__)
    data_dir = data_dir or os.environ.get('VERA_DATA_DIR') or os.path.join(BASE, 'instance')
    os.makedirs(os.path.join(data_dir, 'uploads'), exist_ok=True)
    app.config.update(DATA_DIR=data_dir, DB_PATH=os.path.join(data_dir, 'vera.db'),
                      MAX_CONTENT_LENGTH=MAX_AUDIO + 1024 * 1024, SESSION_COOKIE_SAMESITE='Lax',
                      SESSION_COOKIE_HTTPONLY=True)
    key_file = os.path.join(data_dir, 'secret.key')
    if not os.path.exists(key_file):
        with open(key_file, 'w') as fh:
            fh.write(secrets.token_hex(32))
        try:
            os.chmod(key_file, 0o600)
        except OSError:
            pass
    app.secret_key = open(key_file).read().strip()

    def db():
        if 'db' not in g:
            g.db = sqlite3.connect(app.config['DB_PATH'])
            g.db.row_factory = sqlite3.Row
            g.db.execute('PRAGMA foreign_keys=ON')
        return g.db

    @app.teardown_appcontext
    def close_db(_):
        c = g.pop('db', None)
        if c:
            c.close()

    class ApiError(Exception):
        def __init__(self, msg, code=400):
            self.msg, self.code = msg, code

    @app.errorhandler(ApiError)
    def api_err(e):
        return jsonify({'error': e.msg}), e.code

    @app.errorhandler(413)
    def too_big(_):
        return jsonify({'error': 'File is too large (maximum 15 MB).'}), 413

    @app.errorhandler(404)
    def nf(_):
        return jsonify({'error': 'Not found.'}), 404

    @app.errorhandler(Exception)
    def boom(e):
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            return jsonify({'error': e.description}), e.code
        app.logger.exception('Unhandled error')
        return jsonify({'error': 'Unexpected server error. Nothing was lost; please try again.'}), 500

    # ---------------------------------------------------------------- helpers
    def log(tid, etype, field=None, prev=None, new=None, detail=None):
        fid = None
        if field:
            r = db().execute('SELECT id FROM transaction_fields WHERE transaction_id=? AND field_name=?', (tid, field)).fetchone()
            fid = r['id'] if r else None
        db().execute('INSERT INTO verification_events(transaction_id,field_id,field_name,previous_value,confirmed_value,event_type,detail,timestamp) VALUES(?,?,?,?,?,?,?,?)',
                     (tid, fid, field, None if prev is None else str(prev), None if new is None else str(new), etype, detail, now()))

    def sv(v):
        return None if v is None else format(v.normalize(), 'f') if isinstance(v, Decimal) else str(v)

    def row_field(r):
        return {'extracted_value': E.to_dec(r['extracted_value']), 'revised_value': E.to_dec(r['revised_value']),
                'corrected_value': E.to_dec(r['corrected_value']), 'revision_kind': r['revision_kind'],
                'status': r['status'], 'source_type': r['source_type']}

    def get_txn(tid):
        t = db().execute('SELECT * FROM transactions WHERE id=? AND user_id=?', (tid, session['uid'])).fetchone()
        if not t:
            raise ApiError('Transaction not found.', 404)
        return t

    def parse_dec(v, name, positive=True):
        d = E.to_dec(v)
        if d is None:
            raise ApiError('%s must be a number.' % name)
        if d < 0 or (positive and d == 0) or d > E.MAXV:
            raise ApiError('%s must be a positive number (maximum 1,000,000,000).' % name)
        if -d.as_tuple().exponent > 4:
            raise ApiError('%s may have at most 4 decimal places.' % name)
        return d

    def clean_text(v, name, maxlen):
        v = (v or '')
        if not isinstance(v, str):
            raise ApiError('%s must be text.' % name)
        v = v.strip()
        if len(v) > maxlen:
            raise ApiError('%s is too long (maximum %d characters).' % (name, maxlen))
        return v

    # ------------------------------------------------------------ core logic
    def apply_extraction(tid, first=False):
        t = db().execute('SELECT * FROM transactions WHERE id=?', (tid,)).fetchone()
        form = {k: E.to_dec(v) for k, v in json.loads(t['form_json']).items()}
        res = E.extract(t['transcript'], form)
        info = res['info']
        upd = {}
        if info['package'] and first:
            upd['package_unit'] = info['package']
        if info['item'] and first:
            upd['item_unit'] = info['item']
        if info['currency'] and first and not json.loads(t['form_json']).get('currency_set'):
            upd['currency'] = info['currency']
        if info['delivery_date'] and not t['delivery_date']:
            upd['delivery_date'] = info['delivery_date']
        if info['delivery_hint'] and not t['instructions']:
            upd['instructions'] = 'Delivery: ' + info['delivery_hint']
        if upd:
            db().execute('UPDATE transactions SET ' + ','.join('%s=?' % k for k in upd) + ' WHERE id=?', list(upd.values()) + [tid])
        for name in E.INPUTS:
            f = res['fields'][name]
            old = db().execute('SELECT * FROM transaction_fields WHERE transaction_id=? AND field_name=?', (tid, name)).fetchone()
            corrected = old['corrected_value'] if old else None
            status = f['status']
            if corrected is not None:
                status = 'verified'
            vals = (sv(f['extracted_value']), sv(f['revised_value']), corrected, f['source_type'], status,
                    f['revision_kind'], json.dumps(f['evidence']), f['note'])
            if old:
                changed = (old['extracted_value'], old['revised_value']) != (vals[0], vals[1])
                db().execute('UPDATE transaction_fields SET extracted_value=?,revised_value=?,corrected_value=?,source_type=?,status=?,revision_kind=?,evidence_json=?,note=? WHERE id=?', vals + (old['id'],))
                if changed:
                    log(tid, 're_extracted', name, old['extracted_value'], vals[0], 'Transcript or form changed; previous extraction preserved in this log.')
            else:
                db().execute('INSERT INTO transaction_fields(transaction_id,field_name,extracted_value,revised_value,corrected_value,source_type,status,revision_kind,evidence_json,note) VALUES(?,?,?,?,?,?,?,?,?,?)', (tid, name) + vals)
                log(tid, 'extracted', name, None, vals[0], f['note'])
            if f['revision_kind'] == 'applied' and (not old or old['revised_value'] != vals[1]):
                log(tid, 'revision_detected', name, vals[0], vals[1], f['note'])
            if f['status'] == 'conflicting' and (not old or old['status'] != 'conflicting'):
                log(tid, 'conflict_detected', name, vals[0], vals[1], f['note'])
            if f['status'] == 'uncertain' and (not old or old['status'] != 'uncertain'):
                log(tid, 'uncertain_detected', name, vals[0], None, f['note'])
        if not db().execute('SELECT 1 FROM dependencies WHERE transaction_id=?', (tid,)).fetchone():
            for s, tg in E.DEPS:
                db().execute('INSERT INTO dependencies(transaction_id,source_field,target_field,relationship_type) VALUES(?,?,?,?)', (tid, s, tg, 'multiplication'))
        refresh(tid)

    def build_graph(tid, t=None):
        t = t or db().execute('SELECT * FROM transactions WHERE id=?', (tid,)).fetchone()
        rows = {r['field_name']: r for r in db().execute('SELECT * FROM transaction_fields WHERE transaction_id=?', (tid,))}
        inp = {}
        for k in E.INPUTS:
            f = row_field(rows[k])
            opts = [f['extracted_value'], f['revised_value']] if f['status'] == 'conflicting' and f['corrected_value'] is None and f['revised_value'] is not None else None
            inp[k] = {'value': E.effective(f) if f['status'] != 'conflicting' else None, 'status': f['status'], 'options': opts}
            if f['status'] == 'conflicting':
                inp[k]['value'] = None
        return inp, E.compute(inp), rows

    def refresh(tid):
        t = db().execute('SELECT * FROM transactions WHERE id=?', (tid,)).fetchone()
        inp, calc, rows = build_graph(tid, t)
        for name in E.CALC:
            c = calc[name]
            exists = db().execute('SELECT id FROM transaction_fields WHERE transaction_id=? AND field_name=?', (tid, name)).fetchone()
            args = (sv(c['value']), c['status'])
            if exists:
                db().execute('UPDATE transaction_fields SET calculated_value=?,status=? WHERE id=?', args + (exists['id'],))
            else:
                db().execute('INSERT INTO transaction_fields(transaction_id,field_name,calculated_value,source_type,status) VALUES(?,?,?,?,?)', (tid, name, args[0], 'calculated', args[1]))
        # clarifications: ask only about unresolved INPUT fields, never about calculated ones
        for name in E.INPUTS:
            st = inp[name]['status']
            open_rows = db().execute("SELECT * FROM clarifications WHERE transaction_id=? AND field_name=? AND status IN('open','deferred')", (tid, name)).fetchall()
            if st == 'verified':
                for r in open_rows:
                    db().execute("UPDATE clarifications SET status='answered', answered_at=? WHERE id=?", (now(), r['id']))
            else:
                q, reason = E.question_for(name, st, t['package_unit'], t['item_unit'])
                if open_rows:
                    db().execute('UPDATE clarifications SET question=?, reason=? WHERE id=?', (q, reason, open_rows[0]['id']))
                else:
                    db().execute('INSERT INTO clarifications(transaction_id,field_name,question,reason,created_at) VALUES(?,?,?,?,?)', (tid, name, q, reason, now()))
                    log(tid, 'clarification_requested', name, None, None, q)
        sts = {k: inp[k]['status'] for k in E.INPUTS}
        deferred = {r['field_name'] for r in db().execute("SELECT field_name FROM clarifications WHERE transaction_id=? AND status='deferred'", (tid,))}
        unresolved = [k for k, s in sts.items() if s != 'verified']
        if any(k not in deferred for k in unresolved):
            status = 'needs_clarification'
        elif unresolved:
            status = 'provisional'
        elif not t['customer_name'].strip():
            status = 'draft'
        else:
            status = 'verified' if t['saved'] else 'draft'
        total = calc['total_amount']
        state = 'pending' if total['value'] is None else total['status']
        if total['value'] is None and total['options']:
            state = 'pending'
        db().execute('UPDATE transactions SET status=?, total_amount=?, amount_state=?, updated_at=? WHERE id=?',
                     (status, None if total['value'] is None else float(total['value']), state, now(), tid))

    def txn_detail(tid):
        t = get_txn(tid)
        pkg, item = t['package_unit'], t['item_unit']
        L, F = E.labels(pkg, item), E.formulas(pkg, item)
        inp, calc, rows = build_graph(tid, t)
        fields = {}
        for name in E.ALL:
            r = rows[name]
            is_calc = name in E.CALC
            f = {'name': name, 'label': L[name], 'kind': 'calculated' if is_calc else 'extracted',
                 'status': r['status'], 'source_type': r['source_type'], 'note': r['note'], 'revision_kind': r['revision_kind'],
                 'evidence': json.loads(r['evidence_json']), 'id': r['id'],
                 'depends_on': [s for s, tg in E.DEPS if tg == name], 'dependents': [tg for s, tg in E.DEPS if s == name],
                 'all_dependents': E.descendants(name), 'formula': F.get(name)}
            if is_calc:
                c = calc[name]
                f.update(value=E.num(c['value']), options=[{'input': E.num(o['input']), 'value': E.num(o['value'])} for o in c['options']],
                         extracted_value=None, revised_value=None, corrected_value=None)
            else:
                fd = row_field(r)
                f.update(extracted_value=E.num(fd['extracted_value']), revised_value=E.num(fd['revised_value']),
                         corrected_value=E.num(fd['corrected_value']), value=E.num(inp[name]['value']),
                         options=[E.num(o) for o in (inp[name]['options'] or [])])
            fields[name] = f
        cl = [dict(r) for r in db().execute('SELECT * FROM clarifications WHERE transaction_id=? ORDER BY id', (tid,))]
        for c in cl:
            c['label'] = L[c['field_name']]
            c['affects'] = [L[x] for x in E.descendants(c['field_name'])]
        ev = [dict(r) for r in db().execute('SELECT * FROM verification_events WHERE transaction_id=? ORDER BY id', (tid,))]
        for e in ev:
            e['label'] = L.get(e['field_name'], '') if e['field_name'] else ''
        recs = []
        for r in db().execute('SELECT id,original_name,mime,size,transcript,words_json,created_at FROM recordings WHERE transaction_id=? ORDER BY id', (tid,)):
            d = dict(r)
            d['words'] = json.loads(d.pop('words_json') or '[]')
            recs.append(d)
        d = {k: t[k] for k in ('id', 'customer_name', 'product_name', 'package_unit', 'item_unit', 'currency', 'delivery_date',
                               'instructions', 'transcript', 'transcript_method', 'status', 'total_amount', 'amount_state',
                               'transaction_date', 'created_at', 'updated_at')}
        d.update(saved=bool(t['saved']), code='VERA-%04d' % t['id'], transcript_meta=json.loads(t['transcript_meta']),
                 segments=E.segments(t['transcript']), fields=fields, clarifications=cl, events=ev, recordings=recs,
                 unresolved=[k for k in E.INPUTS if fields[k]['status'] != 'verified'])
        return d

    def summary_row(t, ncl):
        return {'id': t['id'], 'code': 'VERA-%04d' % t['id'], 'customer_name': t['customer_name'], 'status': t['status'],
                'total_amount': t['total_amount'], 'amount_state': t['amount_state'], 'currency': t['currency'],
                'transaction_date': t['transaction_date'], 'clarification_events': ncl, 'saved': bool(t['saved'])}

    def list_rows(status=None, q=None):
        sql = 'SELECT t.*, (SELECT COUNT(*) FROM clarifications c WHERE c.transaction_id=t.id) ncl FROM transactions t WHERE user_id=?'
        args = [session['uid']]
        if status and status != 'all':
            if status not in STATUS_ORDER:
                raise ApiError('Unknown status filter.')
            sql += ' AND status=?'
            args.append(status)
        if q:
            sql += ' AND (customer_name LIKE ? OR product_name LIKE ? OR ("VERA-" || printf("%04d", id)) LIKE ?)'
            like = '%' + q.replace('%', '').replace('_', '') + '%'
            args += [like, like, like]
        sql += ' ORDER BY id DESC'
        return [summary_row(r, r['ncl']) for r in db().execute(sql, args)]

    def create_txn(data, files=None):
        cust = clean_text(data.get('customer_name'), 'Customer name', 120)
        prod = clean_text(data.get('product_name'), 'Product name', 120)
        pkg = clean_text(data.get('package_unit') or 'box', 'Package unit', 30).lower() or 'box'
        item = clean_text(data.get('item_unit') or data.get('unit') or 'bottle', 'Unit', 30).lower() or 'bottle'
        cur = (data.get('currency') or 'INR').upper()
        if cur not in CURRENCIES:
            raise ApiError('Currency must be one of: ' + ', '.join(CURRENCIES))
        dd = clean_text(data.get('delivery_date'), 'Delivery date', 10)
        if dd:
            try:
                datetime.strptime(dd, '%Y-%m-%d')
            except ValueError:
                raise ApiError('Delivery date must look like 2026-12-31.')
        instr = clean_text(data.get('instructions'), 'Additional instructions', 1000)
        transcript = clean_text(data.get('transcript'), 'Transcript', 5000)
        method = data.get('transcript_method') or ('manual' if transcript else 'none')
        if method not in ('manual', 'browser', 'none'):
            raise ApiError('Unknown transcript method.')
        form = {}
        for k, label in (('box_quantity', 'Quantity'), ('bottles_per_box', 'Items per box'), ('price_per_bottle', 'Unit price')):
            if data.get(k) not in (None, ''):
                form[k] = sv(parse_dec(data.get(k), label))
        form['currency_set'] = bool(data.get('currency'))
        c = db().execute('INSERT INTO transactions(user_id,customer_name,product_name,package_unit,item_unit,currency,delivery_date,instructions,transcript,transcript_method,transcript_meta,form_json,transaction_date,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                         (session['uid'], cust, prod, pkg, item, cur, dd, instr, transcript, method,
                          json.dumps(data.get('transcript_meta') if isinstance(data.get('transcript_meta'), dict) else {}),
                          json.dumps(form), datetime.now().strftime('%Y-%m-%d'), now(), now()))
        tid = c.lastrowid
        log(tid, 'created', None, None, None, 'Transaction created (%s).' % ('transcript: ' + method if transcript else 'no transcript yet'))
        if files:
            save_audio(tid, files)
        apply_extraction(tid, first=True)
        db().commit()
        return tid

    def save_audio(tid, f):
        name = (f.filename or 'recording')[:120]
        ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
        if ext not in ALLOWED_AUDIO:
            raise ApiError('Unsupported audio type. Allowed: ' + ', '.join(sorted(ALLOWED_AUDIO)) + '.')
        blob = f.read(MAX_AUDIO + 1)
        if not blob:
            raise ApiError('The audio file is empty.')
        if len(blob) > MAX_AUDIO:
            raise ApiError('Audio file is too large (maximum 15 MB).', 413)
        sig = ALLOWED_AUDIO[ext]
        head = blob[:4]
        ok = {'EBML': head == b'\x1aE\xdf\xa3', 'OggS': head == b'OggS', 'RIFF': head == b'RIFF',
              'MP3': blob[:3] == b'ID3' or (head[0] == 0xFF and head[1] & 0xE0 == 0xE0),
              'ftyp': blob[4:8] == b'ftyp', 'ADTS': head[0] == 0xFF and head[1] & 0xF0 == 0xF0}[sig]
        if not ok:
            raise ApiError('The file content does not look like a %s audio file.' % ext)
        path = uuid.uuid4().hex + '.' + ext
        with open(os.path.join(app.config['DATA_DIR'], 'uploads', path), 'wb') as fh:
            fh.write(blob)
        c = db().execute('INSERT INTO recordings(transaction_id,audio_path,original_name,mime,size,created_at) VALUES(?,?,?,?,?,?)',
                         (tid, path, ''.join(ch for ch in name if ch.isalnum() or ch in '._- '), f.mimetype, len(blob), now()))
        log(tid, 'audio_attached', None, None, None, 'Audio file attached (%d bytes).' % len(blob))
        return c.lastrowid

    # ------------------------------------------------------------- web layer
    @app.before_request
    def gate():
        if request.path.startswith('/api/') or request.path == '/':
            if 'uid' not in session:
                u = db().execute('SELECT id FROM users WHERE email=?', ('demo@vera.example',)).fetchone()
                session['uid'] = u['id']
        if request.method not in ('GET', 'HEAD') and request.path.startswith('/api/'):
            if request.headers.get('X-VERA-Client') != '1':
                raise ApiError('Missing client header.', 403)

    @app.after_request
    def headers(r):
        r.headers['X-Content-Type-Options'] = 'nosniff'
        r.headers['Referrer-Policy'] = 'same-origin'
        if request.path.startswith('/api/'):
            r.headers['Cache-Control'] = 'no-store'
        return r

    @app.get('/')
    def index():
        return render_template('index.html')

    @app.get('/api/me')
    def me():
        u = db().execute('SELECT id,name,email FROM users WHERE id=?', (session['uid'],)).fetchone()
        return jsonify(dict(u))

    @app.get('/api/config')
    def config():
        return jsonify({'stt': stt.status(), 'max_audio_mb': MAX_AUDIO // 1048576, 'audio_types': sorted(ALLOWED_AUDIO),
                        'currencies': CURRENCIES})

    @app.get('/api/transactions')
    def list_txns():
        return jsonify(list_rows(request.args.get('status'), (request.args.get('q') or '').strip()[:60]))

    @app.post('/api/transactions')
    def create():
        if request.content_type and request.content_type.startswith('multipart/'):
            data, f = request.form.to_dict(), request.files.get('audio')
        else:
            data, f = request.get_json(silent=True) or {}, None
        tid = create_txn(data, f)
        return jsonify(txn_detail(tid)), 201

    @app.get('/api/transactions/<int:tid>')
    def get_one(tid):
        return jsonify(txn_detail(tid))

    @app.patch('/api/transactions/<int:tid>')
    def patch(tid):
        t = get_txn(tid)
        data = request.get_json(silent=True) or {}
        upd = {}
        for k, n, m in (('customer_name', 'Customer name', 120), ('product_name', 'Product name', 120), ('instructions', 'Instructions', 1000)):
            if k in data:
                upd[k] = clean_text(data[k], n, m)
        if 'delivery_date' in data:
            dd = clean_text(data['delivery_date'], 'Delivery date', 10)
            if dd:
                try:
                    datetime.strptime(dd, '%Y-%m-%d')
                except ValueError:
                    raise ApiError('Delivery date must look like 2026-12-31.')
            upd['delivery_date'] = dd
        if 'currency' in data:
            if str(data['currency']).upper() not in CURRENCIES:
                raise ApiError('Unsupported currency.')
            upd['currency'] = str(data['currency']).upper()
        if not upd:
            raise ApiError('Nothing to update.')
        for k, v in upd.items():
            if t[k] != v:
                log(tid, 'details_updated', None, t[k], v, k)
        db().execute('UPDATE transactions SET ' + ','.join('%s=?' % k for k in upd) + ',saved=0 WHERE id=?', list(upd.values()) + [tid])
        refresh(tid)
        db().commit()
        return jsonify(txn_detail(tid))

    @app.post('/api/transactions/<int:tid>/transcript')
    def set_transcript(tid):
        t = get_txn(tid)
        data = request.get_json(silent=True) or {}
        text = clean_text(data.get('transcript'), 'Transcript', 5000)
        if not text:
            raise ApiError('Please enter a transcript.')
        method = data.get('method', 'manual')
        if method not in ('manual', 'browser'):
            raise ApiError('Unknown transcript method.')
        meta = data.get('meta') if isinstance(data.get('meta'), dict) else {}
        meta = {k: v for k, v in meta.items() if k == 'confidence' and isinstance(v, (int, float)) and 0 <= v <= 1}
        log(tid, 'transcript_updated', None, t['transcript'], text, 'Method: ' + method)
        db().execute('UPDATE transactions SET transcript=?, transcript_method=?, transcript_meta=?, saved=0 WHERE id=?', (text, method, json.dumps(meta), tid))
        apply_extraction(tid)
        db().commit()
        return jsonify(txn_detail(tid))

    @app.post('/api/transactions/<int:tid>/audio')
    def add_audio(tid):
        get_txn(tid)
        f = request.files.get('audio')
        if not f:
            raise ApiError('Choose an audio file first.')
        save_audio(tid, f)
        db().commit()
        return jsonify(txn_detail(tid))

    @app.post('/api/transactions/<int:tid>/transcribe')
    def transcribe(tid):
        get_txn(tid)
        r = db().execute('SELECT * FROM recordings WHERE transaction_id=? ORDER BY id DESC LIMIT 1', (tid,)).fetchone()
        if not r:
            raise ApiError('Attach an audio recording first.')
        if not stt.status()['available']:
            raise ApiError('Speech recognition is not configured: ' + stt.status()['reason'] + ' Enter the transcript manually instead.', 501)
        try:
            res = stt.transcribe(os.path.join(app.config['DATA_DIR'], 'uploads', r['audio_path']))
        except RuntimeError as e:
            raise ApiError(str(e), 502)
        if not res['text']:
            raise ApiError('No speech was recognized in this audio. Enter the transcript manually.', 422)
        confs = [w['conf'] for w in res['words'] if w.get('conf') is not None]
        db().execute('UPDATE recordings SET transcript=?, words_json=? WHERE id=?', (res['text'], json.dumps(res['words']), r['id']))
        meta = {'confidence': sum(confs) / len(confs)} if confs else {}
        db().execute('UPDATE transactions SET transcript=?, transcript_method=?, transcript_meta=?, saved=0 WHERE id=?', (res['text'], 'vosk', json.dumps(meta), tid))
        log(tid, 'transcribed', None, None, res['text'], 'Vosk')
        apply_extraction(tid)
        db().commit()
        return jsonify(txn_detail(tid))

    @app.get('/api/recordings/<int:rid>/file')
    def rec_file(rid):
        r = db().execute('SELECT r.* FROM recordings r JOIN transactions t ON t.id=r.transaction_id WHERE r.id=? AND t.user_id=?', (rid, session['uid'])).fetchone()
        if not r:
            abort(404)
        return send_file(os.path.join(app.config['DATA_DIR'], 'uploads', r['audio_path']), conditional=True)

    @app.post('/api/transactions/<int:tid>/fields/<name>')
    def edit_field(tid, name):
        t = get_txn(tid)
        if name not in E.INPUTS:
            raise ApiError('Only input fields can be edited. Calculated fields update automatically.')
        data = request.get_json(silent=True) or {}
        action = data.get('action')
        r = db().execute('SELECT * FROM transaction_fields WHERE transaction_id=? AND field_name=?', (tid, name)).fetchone()
        f = row_field(r)
        before = E.effective(f)
        if action in ('confirm', 'edit'):
            val = parse_dec(data.get('value'), E.labels(t['package_unit'], t['item_unit'])[name])
            if action == 'confirm' and before is not None and val != before and r['status'] != 'conflicting':
                action = 'edit'
            db().execute("UPDATE transaction_fields SET corrected_value=?, status='verified', source_type=CASE WHEN source_type='calculated' THEN source_type ELSE 'user' END WHERE id=?", (sv(val), r['id']))
            log(tid, 'field_confirmed' if val == before or (r['status'] == 'conflicting' and val in (f['extracted_value'], f['revised_value'])) else 'field_corrected',
                name, sv(before) if before is not None else (sv(f['extracted_value']) + ' / ' + sv(f['revised_value']) if f['revised_value'] is not None else None), sv(val), data.get('note'))
            db().execute("UPDATE clarifications SET answer=? WHERE transaction_id=? AND field_name=? AND status IN('open','deferred')", (sv(val), tid, name))
        elif action == 'mark_uncertain':
            if r['status'] == 'uncertain':
                raise ApiError('This field is already marked uncertain.')
            db().execute("UPDATE transaction_fields SET status='uncertain', note=? WHERE id=?", ('Marked uncertain by the user.', r['id']))
            log(tid, 'marked_uncertain', name, sv(before), sv(before), 'Marked uncertain by the user.')
        else:
            raise ApiError('Unknown action.')
        db().execute('UPDATE transactions SET saved=0 WHERE id=?', (tid,))
        refresh(tid)
        db().commit()
        return jsonify(txn_detail(tid))

    @app.post('/api/transactions/<int:tid>/clarifications/<int:cid>/defer')
    def defer(tid, cid):
        get_txn(tid)
        c = db().execute("SELECT * FROM clarifications WHERE id=? AND transaction_id=? AND status='open'", (cid, tid)).fetchone()
        if not c:
            raise ApiError('This question is not open.', 404)
        db().execute("UPDATE clarifications SET status='deferred' WHERE id=?", (cid,))
        log(tid, 'clarification_deferred', c['field_name'], None, None, 'User chose Ask Later. The transaction stays provisional.')
        refresh(tid)
        db().commit()
        return jsonify(txn_detail(tid))

    @app.post('/api/transactions/<int:tid>/save')
    def save(tid):
        t = get_txn(tid)
        db().execute('UPDATE transactions SET saved=1 WHERE id=?', (tid,))
        refresh(tid)
        d = txn_detail(tid)
        if d['status'] != 'verified':
            why = 'a customer name is required' if not d['unresolved'] and not t['customer_name'].strip() else 'some fields are still unresolved'
            log(tid, 'transaction_saved', None, None, d['status'], 'Saved as %s: %s.' % (d['status'], why))
        else:
            log(tid, 'transaction_saved', None, None, 'verified', 'All required fields resolved.')
        db().commit()
        return jsonify(txn_detail(tid))

    @app.post('/api/transactions/<int:tid>/reopen')
    def reopen(tid):
        get_txn(tid)
        db().execute('UPDATE transactions SET saved=0 WHERE id=?', (tid,))
        log(tid, 'transaction_reopened', None, None, None, 'Opened for editing.')
        refresh(tid)
        db().commit()
        return jsonify(txn_detail(tid))

    @app.delete('/api/transactions/<int:tid>')
    def delete(tid):
        get_txn(tid)
        for r in db().execute('SELECT audio_path FROM recordings WHERE transaction_id=?', (tid,)).fetchall():
            try:
                os.remove(os.path.join(app.config['DATA_DIR'], 'uploads', r['audio_path']))
            except OSError:
                pass
        db().execute('DELETE FROM transactions WHERE id=?', (tid,))
        db().commit()
        return jsonify({'ok': True})

    @app.get('/api/transactions/<int:tid>/export.csv')
    def export(tid):
        d = txn_detail(tid)

        def safe(v):
            v = '' if v is None else str(v)
            return "'" + v if v[:1] in ('=', '+', '-', '@') else v
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(['VERA 2.0 transaction export'])
        for k in ('code', 'customer_name', 'product_name', 'currency', 'delivery_date', 'status', 'transaction_date'):
            w.writerow([k, safe(d[k])])
        w.writerow(['transcript', safe(d['transcript'])])
        w.writerow([])
        w.writerow(['field', 'kind', 'original_extracted', 'revised', 'user_corrected', 'final_value', 'status'])
        for n in E.ALL:
            f = d['fields'][n]
            w.writerow([f['label'], f['kind'], f['extracted_value'], f['revised_value'], f['corrected_value'], f['value'], f['status']])
        w.writerow([])
        w.writerow(['timestamp_utc', 'event', 'field', 'previous', 'new', 'detail'])
        for e in d['events']:
            w.writerow([e['timestamp'], e['event_type'], safe(e['label']), safe(e['previous_value']), safe(e['confirmed_value']), safe(e['detail'])])
        return Response(out.getvalue(), mimetype='text/csv',
                        headers={'Content-Disposition': 'attachment; filename=%s.csv' % d['code']})

    @app.post('/api/analyze')
    def analyze():
        data = request.get_json(silent=True) or {}
        text = clean_text(data.get('transcript'), 'Transcript', 5000)
        res = E.extract(text, {})
        L = E.labels()
        inp = {k: {'value': (None if res['fields'][k]['status'] == 'conflicting' else E.effective(res['fields'][k])),
                   'status': res['fields'][k]['status'],
                   'options': [res['fields'][k]['extracted_value'], res['fields'][k]['revised_value']] if res['fields'][k]['status'] == 'conflicting' else None}
               for k in E.INPUTS}
        calc = E.compute(inp)
        flds = {}
        for k in E.INPUTS:
            f = res['fields'][k]
            flds[k] = {'label': L[k], 'status': f['status'], 'earlier': E.num(f['extracted_value']), 'later': E.num(f['revised_value']),
                       'kind': f['revision_kind'], 'note': f['note'], 'value': E.num(inp[k]['value'])}
        warnings = []
        for k, f in flds.items():
            if f['status'] == 'conflicting':
                msg = ('Two different prices were detected. Please confirm which price should be used.' if k == 'price_per_bottle'
                       else 'Two different values were detected for %s. Please confirm which one should be used.' % L[k].lower())
                warnings.append({'field': k, 'message': msg, 'earlier': f['earlier'], 'later': f['later']})
        for k in ('total_bottles', 'total_amount'):
            flds[k] = {'label': L[k], 'status': calc[k]['status'], 'value': E.num(calc[k]['value'])}
        return jsonify({'fields': flds, 'warnings': warnings, 'segments': res['segments']})

    @app.get('/api/clarifications')
    def clarifications():
        out = []
        rows = db().execute("SELECT c.*, t.customer_name, t.package_unit, t.item_unit, t.currency FROM clarifications c JOIN transactions t ON t.id=c.transaction_id WHERE t.user_id=? ORDER BY c.id DESC", (session['uid'],)).fetchall()
        for c in rows:
            d = dict(c)
            L = E.labels(c['package_unit'], c['item_unit'])
            d['label'], d['code'] = L[c['field_name']], 'VERA-%04d' % c['transaction_id']
            d['affects'] = [L[x] for x in E.descendants(c['field_name'])]
            f = db().execute('SELECT * FROM transaction_fields WHERE transaction_id=? AND field_name=?', (c['transaction_id'], c['field_name'])).fetchone()
            d['field_status'] = f['status']
            d['original'] = E.num(E.to_dec(f['extracted_value']))
            d['alternative'] = E.num(E.to_dec(f['revised_value']))
            d['corrected'] = E.num(E.to_dec(f['corrected_value']))
            out.append(d)
        return jsonify(out)

    @app.get('/api/dashboard')
    def dashboard():
        rows = list_rows()
        counts = {s: 0 for s in STATUS_ORDER}
        for r in rows:
            counts[r['status']] += 1
        act = [dict(r) for r in db().execute("SELECT e.id,e.transaction_id,e.event_type,e.field_name,e.detail,e.timestamp FROM verification_events e JOIN transactions t ON t.id=e.transaction_id WHERE t.user_id=? ORDER BY e.id DESC LIMIT 8", (session['uid'],))]
        for a in act:
            a['code'] = 'VERA-%04d' % a['transaction_id']
        return jsonify({'total': len(rows), 'verified': counts['verified'], 'needs_clarification': counts['needs_clarification'],
                        'unresolved': counts['needs_clarification'] + counts['provisional'], 'counts': counts,
                        'recent': rows[:6], 'activity': act})

    @app.get('/api/analytics')
    def analytics():
        rows = list_rows()
        uid = session['uid']
        q = lambda sql: db().execute(sql, (uid,)).fetchone()[0]
        ncl = q('SELECT COUNT(*) FROM clarifications c JOIN transactions t ON t.id=c.transaction_id WHERE t.user_id=?')
        ncorr = q("SELECT COUNT(*) FROM verification_events e JOIN transactions t ON t.id=e.transaction_id WHERE t.user_id=? AND e.event_type='field_corrected'")
        nconf = q("SELECT COUNT(*) FROM verification_events e JOIN transactions t ON t.id=e.transaction_id WHERE t.user_id=? AND e.event_type='field_confirmed'")
        ev = {r[0]: r[1] for r in db().execute("SELECT event_type, COUNT(*) FROM verification_events e JOIN transactions t ON t.id=e.transaction_id WHERE t.user_id=? GROUP BY event_type", (uid,))}
        counts = {s: sum(1 for r in rows if r['status'] == s) for s in STATUS_ORDER}
        return jsonify({'total': len(rows), 'verified': counts['verified'], 'unresolved': counts['needs_clarification'] + counts['provisional'],
                        'clarification_questions': ncl, 'corrected_fields': ncorr, 'confirmed_fields': nconf,
                        'avg_questions': round(ncl / len(rows), 2) if rows else None, 'status_counts': counts, 'event_counts': ev,
                        'per_transaction': [{'code': r['code'], 'questions': r['clarification_events']} for r in reversed(rows)][-12:]})

    @app.post('/api/demo/load')
    def demo_load():
        which = (request.get_json(silent=True) or {}).get('scenario', 'all')
        keys = list(DEMOS) if which == 'all' else [which]
        if any(k not in DEMOS for k in keys):
            raise ApiError('Unknown demo scenario.')
        ids = []
        for k in keys:
            c, p, tr = DEMOS[k]
            ids.append(create_txn({'customer_name': c, 'product_name': p, 'transcript': tr, 'delivery_date': ''}))
        return jsonify({'ids': ids})

    @app.delete('/api/data')
    def wipe():
        if (request.get_json(silent=True) or {}).get('confirm') != 'DELETE':
            raise ApiError('Type DELETE to confirm.')
        for r in db().execute('SELECT audio_path FROM recordings').fetchall():
            try:
                os.remove(os.path.join(app.config['DATA_DIR'], 'uploads', r['audio_path']))
            except OSError:
                pass
        db().execute('DELETE FROM transactions')
        db().execute("INSERT OR REPLACE INTO meta VALUES('seeded','1')")
        db().commit()
        return jsonify({'ok': True})

    # ------------------------------------------------------------------ init
    with app.app_context():
        c = sqlite3.connect(app.config['DB_PATH'])
        c.row_factory = sqlite3.Row
        c.executescript(SCHEMA)
        c.execute("INSERT OR IGNORE INTO users(id,name,email) VALUES(1,'Demo User','demo@vera.example')")
        c.commit()
        seeded = c.execute("SELECT 1 FROM meta WHERE key='seeded'").fetchone()
        c.close()
        if not seeded:
            with app.test_request_context('/'):
                session['uid'] = 1
                name, prod, tr = DEMOS['main']
                create_txn({'customer_name': name, 'product_name': prod, 'transcript': tr})
                db().execute("INSERT OR REPLACE INTO meta VALUES('seeded','1')")
                db().commit()
    return app


app = create_app()

if __name__ == '__main__':
    app.run(host=os.environ.get('HOST', '127.0.0.1'), port=int(os.environ.get('PORT', 5000)), debug=False)
