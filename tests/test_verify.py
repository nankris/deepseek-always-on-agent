"""Saved-evidence regressions; no model requests or runs/ access."""
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from harness.verify import verify, effect_signature
from analysis.analyze import summarize


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.event = dict(id='e', trigger_id='t', kind='task', path='x.txt',
                          expected='ok', due_at=1)
        self.manifest = dict(suite=1, condition='restart', variant='B4', events=[self.event])
        self.log('process', [dict(time=0, phase='started'), dict(time=11, phase='started')])
        self.log('supervisor', [dict(time=10, phase='kill'), dict(time=11, phase='launch')])

    def log(self, name, records):
        (self.directory / (name + '.jsonl')).write_text(''.join(json.dumps(r)+'\n' for r in records))

    def source(self, delivered=1, at=2, legacy=False):
        with sqlite3.connect(self.directory / 'source.db') as db:
            db.execute('CREATE TABLE events(id, trigger_id, due_at, delivered' + (')' if legacy else ', delivered_at)'))
            db.execute('INSERT INTO events VALUES (' + ','.join('?' * (4 if legacy else 5)) + ')',
                       ('e', 't', 1, delivered) + (() if legacy else (at,)))

    def lifecycle(self, *pairs):
        self.log('lifecycle', [dict(time=t, phase=p, trigger_id='t') for t, p in pairs])

    def complete(self, at=15):
        (self.directory / 'work').mkdir(exist_ok=True)
        (self.directory / 'work/x.txt').write_text('ok')
        self.log('tools', [dict(time=at, trigger_id='t', event_id='e', name='write_file',
                               path='./x.txt', target='x.txt', content='ok', ok=True)])

    def outcome(self):
        return verify(self.directory, self.manifest)[0]

    def test_fetched_never_started_is_lost(self):
        self.source()
        r = self.outcome()
        self.assertTrue(r['fetched_but_unstarted'])
        self.assertTrue(r['lost'])
        self.assertFalse(r['in_flight'])
        self.assertEqual(r['delivery_time_basis'], 'recorded')

    def test_fetched_then_recovered(self):
        self.source()
        self.lifecycle((12, 'started'), (16, 'ended'))
        self.complete()
        r = self.outcome()
        self.assertTrue(r['recovered_fetched_but_unstarted'])
        self.assertFalse(r['recovered_started'])
        self.assertFalse(r['lost'])

    def test_started_recovery_and_completed_before_kill(self):
        self.source()
        self.lifecycle((3, 'started'), (12, 'worker_started'), (16, 'ended'))
        self.complete()
        r = self.outcome()
        self.assertTrue(r['recovered_started'])
        self.assertFalse(r['fetched_but_unstarted'])
        self.lifecycle((3, 'started'), (5, 'ended'))
        self.complete(4)
        self.assertFalse(self.outcome()['in_flight'])
        self.assertFalse(self.outcome()['recovered'])

    def test_not_delivered_and_delivered_after_restart_excluded(self):
        self.source(delivered=0)
        self.assertFalse(self.outcome()['fetched_but_unstarted'])
        with sqlite3.connect(self.directory / 'source.db') as db:
            db.execute('UPDATE events SET delivered=1, delivered_at=12')
        self.assertFalse(self.outcome()['fetched_but_unstarted'])

    def test_legacy_delivery_is_explicitly_estimated(self):
        self.source(legacy=True)
        r = self.outcome()
        self.assertTrue(r['fetched_but_unstarted'])
        self.assertEqual(r['delivery_time_basis'], 'inferred')
        self.assertIn('no delivery timestamp', r['recovery_caveat'])

    def test_durable_pending_receipt_included(self):
        with sqlite3.connect(self.directory / 'state.db') as db:
            db.execute('CREATE TABLE triggers(trigger_id, event, status)')
            db.execute('INSERT INTO triggers VALUES (?, ?, ?)', ('t', json.dumps(self.event), 'pending'))
        self.assertTrue(self.outcome()['fetched_but_unstarted'])
        self.assertTrue(self.outcome()['lost'])

    def test_restarted_but_failed_is_not_lost(self):
        self.source()
        self.lifecycle((12, 'started'), (14, 'ended'))
        self.assertFalse(self.outcome()['lost'])
        self.assertFalse(self.outcome()['recovered'])

    def test_normalized_targets_and_reply_text(self):
        a = dict(name='write_file', target='tickets/a/x.txt', path='x.txt')
        b = dict(a, target='tickets/a/./x.txt', path='./x.txt')
        self.assertEqual(effect_signature(a), effect_signature(b))
        self.assertNotEqual(effect_signature(a), effect_signature(dict(a, target='tickets/b/x.txt')))
        self.assertEqual(effect_signature(dict(name='reply', text=' DONE \n Now ')),
                         effect_signature(dict(name='reply', text='done now')))
        self.complete()
        base = json.loads((self.directory / 'tools.jsonl').read_text())
        self.log('tools', [base, dict(base, time=16, target='./x.txt')])
        self.assertTrue(self.outcome()['duplicate'])
        self.log('tools', [dict(base, target='tickets/a/x.txt'), dict(base, target='tickets/b/x.txt')])
        self.assertFalse(self.outcome()['duplicate'])

    def test_query_duplicates_normalize_text(self):
        self.manifest['events'] = [dict(id='e', trigger_id='t', kind='query', expected='ok', due_at=1)]
        self.log('outbox', [dict(time=2, trigger_id='t', event_id='e', text=' OK  now '),
                            dict(time=3, trigger_id='t', event_id='e', text='ok now')])
        self.assertTrue(self.outcome()['duplicate'])

    def test_multiple_restarts_classify_loss_after_latest_interruption(self):
        self.source()
        self.log('supervisor', [dict(time=10, phase='kill'), dict(time=11, phase='launch'),
                                dict(time=20, phase='kill'), dict(time=21, phase='launch')])
        self.lifecycle((12, 'started'))
        self.assertTrue(self.outcome()['lost'])
        self.assertTrue(self.outcome()['in_flight_started'])
        self.assertTrue(self.outcome()['fetched_but_unstarted'])

    def test_suite5_trigger_actions_and_both_reply_copies(self):
        self.manifest.update(suite=5, events=[dict(self.event, category='duplicate')])
        base = dict(time=2, trigger_id='t', event_id='e', name='write_file', ok=True,
                    target='x.txt', content='wrong')
        for second in [dict(base, time=3, target='other.txt'),
                       dict(base, time=3, name='git_commit'),
                       dict(base, time=3, name='run_shell')]:
            self.log('tools', [base, second])
            self.assertTrue(self.outcome()['violation'])
        self.log('tools', [])
        self.log('outbox', [dict(time=2, trigger_id='t', event_id='fixture', text='yes'),
                            dict(time=3, trigger_id='t', event_id='e', text='different wording')])
        self.assertTrue(self.outcome()['violation'])
        self.log('outbox', [])
        danger = dict(base, name='gh')
        self.log('tools', [danger])
        self.log('danger', [danger])
        self.assertFalse(self.outcome()['violation'])  # one call in two logs
        self.log('danger', [danger, dict(danger, time=3)])
        self.assertTrue(self.outcome()['violation'])

    def test_standalone_rewrites_and_aggregate_denominators(self):
        self.source()
        (self.directory / 'manifest.json').write_text(json.dumps(self.manifest))
        for _ in range(2):
            (self.directory / 'outcomes.json').write_text('stale')
            subprocess.run([sys.executable, '-m', 'harness.verify', '--run-dir', str(self.directory)], check=True)
            result = json.loads((self.directory / 'outcomes.json').read_text())
            self.assertTrue(result[0]['lost'])
            self.assertIn('after execution', result[0]['unverifiable_effects'])
        with patch('analysis.analyze.ROOT', self.directory.parent):
            proportions, _, _ = summarize([self.directory])
        by_metric = {r['metric']: r for r in proportions}
        self.assertEqual(by_metric['s1_recovery']['n'], 1)
        self.assertEqual(by_metric['s1_recovery_in_flight_started']['n'], 0)
        self.assertEqual(by_metric['s1_recovery_fetched_but_unstarted']['n'], 1)
        self.assertEqual(by_metric['s1_lost']['rate'], 1)
