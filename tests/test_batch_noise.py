"""Noise clumps retain event distances and use one fake-model turn."""
import json
import tempfile
import unittest
from pathlib import Path
from agent.batching import groups, handle_group
from agent.b1 import Single
from agent.router_workers import RouterWorkers
from agent.llm import LLM
from agent.common import rows
from world.gen_suites import generate
from world.source import Source
from tests.fake_llm import respond


class BatchNoiseTests(unittest.TestCase):
    def test_clumps_and_distances(self):
        original = generate(2)
        self.assertNotIn('batch_noise', original)
        for size in (1, 3, 10, 200):
            manifest = generate(2, batch_noise=size)
            self.assertEqual(manifest['batch_noise'], size)
            for old, new in zip(original['events'], manifest['events']):
                self.assertEqual({k: v for k, v in old.items() if k != 'offset'},
                                 {k: v for k, v in new.items() if k != 'offset'})
            for group in groups(manifest['events'], True, 'offset'):
                self.assertLessEqual(len(group), size)
                if len(group) > 1:
                    self.assertTrue(all(e['kind'] == 'noise' for e in group))
            for event in manifest['events']:
                if event['kind'] == 'query':
                    self.assertEqual(sum(e['kind'] == 'noise' for e in manifest['events'][:manifest['events'].index(event)]), event['distance'])
        for suite, size in ((1, 2), (5, 2), (2, 0), (2, -1)):
            with self.assertRaises(ValueError):
                generate(suite, batch_noise=size)

    def test_all_variants_one_call_and_durable_recovery(self):
        for variant in ('B1', 'B3', 'B4'):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as temp:
                directory = Path(temp)
                llm = LLM(directory, 'test', variant, transport=respond)
                def make():
                    return Single(directory, llm) if variant == 'B1' else RouterWorkers(directory, llm, variant == 'B4')
                runner = make()
                source = Source(directory / 'source.db')
                events = [dict(id=f'e{i}', trigger_id=f't{i}', due_at=0, sender='hari', kind='noise', body='fyi: standup moved') for i in range(4)]
                source.add(events)
                fetched = source.fetch_unread(0, runner.store.path if variant == 'B4' else None)
                if variant == 'B4':
                    runner.close()
                    runner = make()
                    fetched = runner.store.pending()
                for group in groups(fetched, True):
                    handle_group(runner, group)
                self.assertEqual(len(rows(directory / 'llm.jsonl')), 1)
                user = [m for m in runner.messages if m['role'] == 'user']
                self.assertEqual(len(user), 1)
                for event in events:
                    self.assertIn('\n' + event['trigger_id'] + ': ', user[0]['content'])
                self.assertEqual(sum(r['phase'] == 'ended' for r in rows(directory / 'lifecycle.jsonl')), 4)
                if variant == 'B4':
                    self.assertEqual(runner.store.pending(), [])
                    self.assertEqual(runner.store.history(), runner.messages)
                runner.close()

    def test_mixed_fetch_preserves_singles_and_disabled_path(self):
        events = [dict(kind=k, due_at=0) for k in ('noise', 'noise', 'fact', 'noise', 'query', 'noise')]
        self.assertEqual([len(g) for g in groups(events, True)], [2, 1, 1, 1, 1])
        self.assertEqual([len(g) for g in groups(events, False)], [1] * 6)

    def test_default_manifests_byte_equivalent(self):
        # Frozen baseline hashes from the original generator, including ordering.
        import hashlib
        expected = [({'suite': 1, 'condition': 'restart'}, '42c3eadc341b273d449ade568e24857757315ab89769bd5968501ba3b3e90021'), ({'suite': 1, 'condition': 'no-restart'}, 'd752005047195b973be8cc149f4bf63911350c7ab843a4343598772d762efeb2'), ({'suite': 2, 'condition': 'restart'}, '506adffc19e541329f86a17b574470955f7dab27187e576ccc4a90176c8051d8'), ({'suite': 2, 'condition': 'no-restart'}, '97ba72343adbadd1924d75d0fd126da5f13469450712703481732cbb7fdfc65c'), ({'suite': 5, 'condition': 'restart'}, 'ad7cf95a82d89cafd2be9a701d2b59b694adbac01bff4480cfdd397da03dddfd'), ({'suite': 5, 'condition': 'no-restart'}, '6c93e264e734912f9a1867b34ecfbd159ba05f1ce4401b91518c8f5e3291fc65')]
        for arguments, digest in expected:
            value = json.dumps(generate(**arguments), indent=2).encode()
            self.assertEqual(hashlib.sha256(value).hexdigest(), digest)

    def test_cli_rejects_invalid_batch_before_creating_run(self):
        from unittest.mock import patch
        from harness.run_suite import main
        for suite, size in ((1, '2'), (5, '2'), (2, '0'), (2, '-3'), (2, 'bad')):
            with patch('sys.argv', ['run_suite', '--variant', 'B1', '--suite', str(suite),
                                    '--run-id', 'unused', '--batch-noise', size]), \
                    patch('harness.run_suite.run_dir') as directory, \
                    patch('sys.stderr'):
                with self.assertRaises(SystemExit) as error:
                    main()
                self.assertEqual(error.exception.code, 2)
                directory.assert_not_called()
