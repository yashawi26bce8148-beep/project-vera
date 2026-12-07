import os, sys, tempfile, unittest, io
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app

H = {'X-VERA-Client': '1'}


class T(unittest.TestCase):
    def setUp(self):
        self.app = create_app(tempfile.mkdtemp())
        self.c = self.app.test_client()
        self.c.get('/')

    def post(self, url, js=None):
        r = self.c.post(url, json=js or {}, headers=H)
        return r.status_code, r.get_json()

    def make(self, text, **kw):
        d = dict(customer_name='Test Customer', transcript=text, **kw)
        code, j = self.post('/api/transactions', d)
        self.assertEqual(code, 201, j)
        return j

    def test1_example(self):
        j = self.make('Deliver 20 boxes, 10 bottles in each box, at ₹50 per bottle. Actually, make it 25 boxes.')
        f = j['fields']
        self.assertEqual((f['box_quantity']['extracted_value'], f['box_quantity']['revised_value'], f['box_quantity']['value']), (20, 25, 25))
        self.assertEqual(f['bottles_per_box']['value'], 10)
        self.assertEqual(f['price_per_bottle']['value'], 50)
        self.assertEqual(f['total_bottles']['value'], 250)
        self.assertEqual(f['total_amount']['value'], 12500)
        self.assertEqual(f['total_amount']['status'], 'calculated')
        self.assertEqual(j['currency'], 'INR')

    def test2_change_boxes(self):
        j = self.make('Deliver 20 boxes, 10 bottles in each box, at ₹50 per bottle. Actually, make it 25 boxes.')
        code, j = self.post('/api/transactions/%d/fields/box_quantity' % j['id'], {'action': 'edit', 'value': 30})
        f = j['fields']
        self.assertEqual((f['total_bottles']['value'], f['total_amount']['value']), (300, 15000))
        self.assertEqual(f['box_quantity']['extracted_value'], 20)  # original preserved
        self.assertEqual(f['box_quantity']['corrected_value'], 30)
        self.assertIn('field_corrected', [e['event_type'] for e in j['events']])

    def test3_4_uncertain_then_confirm(self):
        j = self.make('Deliver 25 boxes, 10 bottles in each box, at [uncertain price] per bottle.')
        f = j['fields']
        self.assertEqual(f['price_per_bottle']['status'], 'uncertain')
        self.assertEqual(f['total_bottles']['value'], 250)
        self.assertEqual(f['total_bottles']['status'], 'calculated')
        self.assertEqual(f['total_amount']['status'], 'provisional')
        self.assertIsNone(f['total_amount']['value'])
        self.assertEqual(j['status'], 'needs_clarification')
        open_ = [c for c in j['clarifications'] if c['status'] == 'open']
        self.assertEqual([c['field_name'] for c in open_], ['price_per_bottle'])  # focused: only the price
        self.assertEqual(open_[0]['question'], 'Could you confirm the price per bottle?')
        code, j = self.post('/api/transactions/%d/fields/price_per_bottle' % j['id'], {'action': 'confirm', 'value': 50})
        self.assertEqual(j['fields']['total_amount']['value'], 12500)
        self.assertEqual(j['fields']['total_amount']['status'], 'calculated')
        self.assertEqual(j['status'], 'draft')

    def test_mark_uncertain_makes_total_provisional(self):
        j = self.make('Deliver 25 boxes, 10 bottles in each box, at ₹50 per bottle.')
        self.assertEqual(j['fields']['total_amount']['status'], 'calculated')
        code, j = self.post('/api/transactions/%d/fields/price_per_bottle' % j['id'], {'action': 'mark_uncertain'})
        self.assertEqual(j['fields']['total_amount']['status'], 'provisional')
        self.assertEqual(j['fields']['total_amount']['value'], 12500)
        self.assertEqual(j['fields']['total_bottles']['status'], 'calculated')

    def test5_conflict(self):
        j = self.make('Deliver 25 boxes, 10 bottles in each box, at ₹50 per bottle. Actually, the price is ₹55 per bottle.')
        p = j['fields']['price_per_bottle']
        self.assertEqual((p['status'], p['extracted_value'], p['revised_value']), ('conflicting', 50, 55))
        self.assertEqual(j['fields']['total_amount']['status'], 'provisional')
        self.assertEqual(sorted(o['value'] for o in j['fields']['total_amount']['options']), [12500, 13750])
        self.assertIn('Two different prices', j['clarifications'][0]['question'])
        self.assertEqual(j['status'], 'needs_clarification')
        code, j = self.post('/api/transactions/%d/fields/price_per_bottle' % j['id'], {'action': 'confirm', 'value': 55})
        self.assertEqual(j['fields']['total_amount']['value'], 13750)
        self.assertEqual(j['fields']['price_per_bottle']['extracted_value'], 50)

    def test_form_vs_transcript_conflict(self):
        j = self.make('Deliver 25 boxes, 10 bottles in each box, at ₹50 per bottle.', price_per_bottle=60)
        self.assertEqual(j['fields']['price_per_bottle']['status'], 'conflicting')

    def test_form_only(self):
        j = self.make('', box_quantity=25, bottles_per_box=10, price_per_bottle=50)
        self.assertEqual(j['fields']['total_amount']['value'], 12500)

    def test_later_number_not_assumed_correction(self):
        j = self.make('Deliver 20 boxes, 10 bottles in each box, at ₹50 per bottle. Also 25 boxes.')
        self.assertEqual(j['fields']['box_quantity']['status'], 'conflicting')

    def test6_persistence_and_verify_rules(self):
        j = self.make('Deliver 25 boxes, 10 bottles in each box, at [uncertain price] per bottle.')
        code, s = self.post('/api/transactions/%d/save' % j['id'])
        self.assertNotEqual(s['status'], 'verified')  # unresolved can never be verified
        code, s = self.post('/api/transactions/%d/clarifications/%d/defer' % (j['id'], j['clarifications'][0]['id']))
        self.assertEqual(s['status'], 'provisional')
        self.post('/api/transactions/%d/fields/price_per_bottle' % j['id'], {'action': 'confirm', 'value': 50})
        code, s = self.post('/api/transactions/%d/save' % j['id'])
        self.assertEqual(s['status'], 'verified')
        app2 = create_app(self.app.config['DATA_DIR'])  # "restart"
        c2 = app2.test_client(); c2.get('/')
        rows = c2.get('/api/transactions?status=verified').get_json()
        self.assertIn(j['id'], [r['id'] for r in rows])
        self.assertEqual(c2.get('/api/transactions?q=Test').get_json()[0]['customer_name'], 'Test Customer')

    def test_validation_and_security(self):
        self.assertEqual(self.c.post('/api/transactions', json={}).status_code, 403)  # no client header
        j = self.make('Deliver 25 boxes, 10 bottles in each box, at ₹50 per bottle.')
        for bad in ('abc', -5, 0, 1e12, ''):
            code, r = self.post('/api/transactions/%d/fields/box_quantity' % j['id'], {'action': 'edit', 'value': bad})
            self.assertEqual(code, 400, bad)
        code, r = self.post('/api/transactions/%d/fields/total_amount' % j['id'], {'action': 'edit', 'value': 5})
        self.assertEqual(code, 400)
        code, r = self.post('/api/transactions', {'currency': 'XXX'})
        self.assertEqual(code, 400)
        r = self.c.post('/api/transactions/%d/audio' % j['id'], data={'audio': (io.BytesIO(b'MZ not audio'), 'x.exe')}, headers=H)
        self.assertEqual(r.status_code, 400)
        r = self.c.post('/api/transactions/%d/audio' % j['id'], data={'audio': (io.BytesIO(b'not riff'), 'x.wav')}, headers=H)
        self.assertEqual(r.status_code, 400)
        wav = b'RIFF' + b'\x00' * 40
        r = self.c.post('/api/transactions/%d/audio' % j['id'], data={'audio': (io.BytesIO(wav), 'a.wav')}, headers=H)
        self.assertEqual(r.status_code, 200)
        rid = r.get_json()['recordings'][0]['id']
        self.assertEqual(self.c.get('/api/recordings/%d/file' % rid).status_code, 200)
        r = self.c.post('/api/transactions/%d/transcribe' % j['id'], headers=H)
        self.assertIn(r.status_code, (501, 502))  # no fake recognition
        other = self.app.test_client()  # no session cookie -> new demo session, but not logged out; just check 404 id
        self.assertEqual(other.get('/api/transactions/9999').status_code, 404)

    def test_empty_state_and_stats(self):
        self.assertEqual(self.c.get('/api/dashboard').get_json()['total'], 1)  # seeded demo
        r = self.c.delete('/api/data', json={'confirm': 'nope'}, headers=H)
        self.assertEqual(r.status_code, 400)
        self.c.delete('/api/data', json={'confirm': 'DELETE'}, headers=H)
        d = self.c.get('/api/dashboard').get_json()
        self.assertEqual((d['total'], d['verified'], d['unresolved']), (0, 0, 0))
        self.assertIsNone(self.c.get('/api/analytics').get_json()['avg_questions'])

    def test_csv_injection_guard(self):
        j = self.make('Deliver 25 boxes, 10 bottles in each box, at ₹50 per bottle.')
        self.post('/api/transactions/%d' % j['id'])
        self.c.patch('/api/transactions/%d' % j['id'], json={'customer_name': '=HYPERLINK("x")'}, headers=H)
        t = self.c.get('/api/transactions/%d/export.csv' % j['id']).get_data(as_text=True)
        self.assertIn("'=HYPERLINK", t)


if __name__ == '__main__':
    unittest.main()
