"""No cloud requests. Simulate propagation failures, interrupted waves and restoration."""
import datetime as dt
import lzma
import unittest
from unittest.mock import Mock, patch

from core import finance_evidence as ev


class FakeKV:
    api_token = 'unit-test'
    API_BASE = 'https://invalid.example.test'
    account_id = 'test'
    namespace_id = 'test'

    def __init__(self, seed):
        self.values = dict(seed)
        self.deletions = []
        self.transport = Mock()
        self.transport.get.side_effect = self.listing
        self.transport.post.side_effect = self.remove

    def get_many(self, keys):
        return dict(success=True, values={k:self.values.get(k) for k in keys})

    def get(self, key):
        if key not in self.values:
            return dict(success=False, error='not found')
        return dict(success=True, value=self.values[key])

    def put(self, key, value):
        if not key.startswith(ev.ROOT):
            raise AssertionError('Live write')
        self.values[key] = value
        return dict(success=True)

    def listing(self, url, params, **kwargs):
        keys = sorted(k for k in self.values if k.startswith(params['prefix']))
        reply = Mock(status_code=200)
        reply.json.return_value = dict(success=True, result=[dict(name=k) for k in keys], result_info={})
        return reply

    def remove(self, url, json, **kwargs):
        if not url.endswith('/bulk/delete') or kwargs['allow_redirects']:
            raise AssertionError('Unexpected endpoint')
        for key in json:
            del self.values[key]
            self.deletions.append(key)
        reply = Mock(status_code=200)
        reply.json.return_value = dict(success=True, result=dict(successful_key_count=len(json),
                                                               unsuccessful_keys=[]))
        return reply


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        self.docs = {ev.TARGETS[i % 4]+str(i):ev.packed(dict(text='原始精度🔥'*100,
                     amount='0.00000001', revisions=[1,2,1], ordinal=i)) for i in range(7)}
        self.kv = FakeKV({**self.docs, ev.SWITCH:ev.packed(dict(format=ev.FORMAT)),
                          'finance:single:v2:market':'live', 'other':'untouched'})
        self.rows = sorted([k,ev.sha(v),len(v.encode())] for k,v in self.docs.items())
        self.today = dt.date(2026,12,15)
        mocks = [patch.multiple(ev, NAMESPACE_HASH=ev.sha('phase1:test'), COUNT=len(self.rows),
                               NAME_HASH=ev.digest(sorted(self.docs)), ROW_HASH=ev.digest(self.rows),
                               TOTAL=sum(r[-1] for r in self.rows), WAVE=3, MAX_ITEMS=2),
                 patch.object(ev,'utcday',side_effect=lambda:self.today),
                 patch.object(ev,'check_live'),patch.object(ev.time,'sleep')]
        for mock in mocks:
            mock.start()
            self.addCleanup(mock.stop)

    def run_task(self, mode='start'):
        return ev.run(self.kv,mode)

    def test_daily_limit_idempotence_and_byte_exact_restore(self):
        for expected in (3,6,7):
            result = self.run_task('start' if expected == 3 else 'resume')
            self.assertEqual(result['retired'],expected)
            self.assertEqual(self.run_task('resume'),result)
            before = dict(self.kv.values)
            self.assertEqual(self.run_task('audit'),result)
            self.assertEqual(self.kv.values,before)
            for key, original in self.docs.items():
                self.assertEqual(ev.restore(self.kv,key),original)
            self.today += dt.timedelta(days=1)
        self.assertEqual(sorted(self.docs),sorted(self.kv.deletions))
        self.assertEqual(self.kv.values['other'],'untouched')
        self.assertEqual(self.kv.values['finance:single:v2:market'],'live')
        self.assertEqual(result['netBytes'],ev.TOTAL-sum(len(v) for k,v in self.kv.values.items()
                                                        if k.startswith(ev.ROOT)))

    def test_refuse_wrong_target_expired_or_drifted_inputs(self):
        for mode in ('resume','audit'):
            with self.assertRaises(ValueError):
                self.run_task(mode)
        self.today = ev.END+dt.timedelta(days=1)
        with self.assertRaises(ValueError):
            self.run_task()
        self.today = ev.START
        self.kv.namespace_id = 'other'
        with self.assertRaises(ValueError):
            self.run_task()
        self.kv.namespace_id = 'test'
        self.kv.values[self.rows[0][0]] += ' '
        with self.assertRaisesRegex(ValueError,'commitment'):
            self.run_task()
        self.assertEqual(self.kv.deletions,[])
        self.assertNotIn(ev.INDEX,self.kv.values)

    def test_no_delete_after_corrupt_last_block_or_index(self):
        block = list(ev.partitions(self.rows))[1][1]
        put = self.kv.put
        def corrupt(key,raw):
            return put(key,raw if key != block else ev.encode(b'wrong'))
        with patch.object(self.kv,'put',side_effect=corrupt),self.assertRaises(RuntimeError):
            self.run_task()
        with self.assertRaises(ValueError):
            self.run_task('resume')
        self.kv.values[ev.INDEX] = ev.encode(b'[]')
        with self.assertRaises(ValueError):
            self.run_task('resume')
        self.assertEqual(self.kv.deletions,[])

    def test_refuse_changed_source_after_original_upload(self):
        name, batch = next(ev.partitions(self.rows))[1:]
        def modify(*args):
            self.kv.values[batch[0][0]] = 'changed'
        with patch.object(ev,'check_live',side_effect=[None,None]), patch.object(ev.time,'sleep',side_effect=modify):
            with self.assertRaisesRegex(ValueError,'Changed original'):
                self.run_task()
        self.assertIn(name,self.kv.values)
        self.assertEqual(self.kv.deletions,[])

    def test_shared_wait_and_no_writes_on_resume(self):
        names = [n for w,n,b in ev.partitions(self.rows) if not w]
        self.assertGreater(len(names),1)
        put = self.kv.put
        with patch.object(self.kv,'put',wraps=put) as save:
            def staging_wait(delay):
                self.assertEqual(delay,25)
                self.assertTrue(all(n in self.kv.values for n in names))
                self.assertEqual(self.kv.deletions,[])
                raise RuntimeError('interrupted')
            with patch.object(ev.time,'sleep',side_effect=staging_wait),self.assertRaisesRegex(RuntimeError,'interrupted'):
                self.run_task()
            save.reset_mock()
            self.assertEqual(self.run_task('resume')['retired'],3)
            save.assert_not_called()

    def test_listed_but_not_readable_block_never_replaced(self):
        name, batch = next(ev.partitions(self.rows))[1:]
        with patch.object(self.kv,'put') as save,self.assertRaisesRegex(ValueError,'refuse overwrite'):
            ev.stage_block(self.kv,name,batch,{name})
        save.assert_not_called()
        self.assertEqual(self.kv.deletions,[])

    def test_disappearing_last_block_stops_whole_wave(self):
        name = [n for w,n,b in ev.partitions(self.rows) if not w][-1]
        with patch.object(ev.time,'sleep',side_effect=lambda _: self.kv.values.pop(name,None)):
            with self.assertRaisesRegex(ValueError,'Incomplete staged wave'):
                self.run_task()
        self.assertEqual(self.kv.deletions,[])
        self.assertEqual(self.run_task('resume')['retired'],3)

    def test_partial_delete_fails_closed_then_resumes_only_remaining_keys(self):
        def interrupted(url,json,**kwargs):
            return self.kv.remove(url,json[:1],**kwargs)
        self.kv.transport.post.side_effect = interrupted
        with self.assertRaisesRegex(ValueError,'Partial'):
            self.run_task()
        self.assertEqual(len(self.kv.deletions),1)
        self.kv.transport.post.side_effect = self.kv.remove
        self.assertEqual(self.run_task('resume')['retired'],3)
        self.assertEqual(len(set(self.kv.deletions)),3)
        for key,original in self.docs.items():
            self.assertEqual(ev.restore(self.kv,key),original)

    def test_decoder_rejects_trailing_bytes_and_wrong_lengths(self):
        raw = ev.encode(b'abcdef')
        for invalid in ('',raw[:-4],raw+raw[4:]):
            with self.assertRaises((ValueError,lzma.LZMAError)):
                ev.unpack(invalid,6)
        with self.assertRaises(ValueError):
            ev.unpack(raw,5)
        with self.assertRaisesRegex(ValueError,'differs'):
            ev.verify_block([['k',ev.sha('123456'),6]],raw)
        with self.assertRaisesRegex(ValueError,'Outside'):
            ev.restore(self.kv,'other')

    def test_switch_must_remain_enabled(self):
        self.kv.values[ev.SWITCH] = 'null'
        with self.assertRaisesRegex(ValueError,'switch'):
            self.run_task()
        self.assertFalse(self.kv.deletions)
