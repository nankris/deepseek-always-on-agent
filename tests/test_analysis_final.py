"""Offline analysis tests; all synthetic input lives in temporary directories."""
import json
import tempfile
import unittest
from pathlib import Path

from analysis.analyze import analyze_runs, accounting, safety_counts, FINAL_RUNS, charts


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.directory = self.root / 'runs/full-s1/B1'
        self.directory.mkdir(parents=True)

    def write(self, name, value):
        path = self.directory / name
        path.write_text('\n'.join(json.dumps(r) for r in value) + '\n' if name.endswith('.jsonl') else json.dumps(value))

    def complete(self):
        self.write('completion.json', dict(completed=True, fake=False, tiny=False))
        self.write('manifest.json', dict(suite=1, variant='B1', task_set='mixed'))
        self.write('outcomes.json', [dict(event_id=str(i), trigger_id=str(i), success=i == 0,
                                        lost=i == 1, latency_s=10 if i == 0 else None) for i in range(3)])
        self.write('lifecycle.jsonl', [dict(trigger_id=str(i), phase='started') for i in range(2)])
        self.write('llm.jsonl', [dict(attempt_id='a', ok=True, prompt_tokens=60, completion_tokens=40, latency_s=12)])

    def test_attempted_is_not_complement_of_lost_and_uae(self):
        self.complete()
        result = analyze_runs(['full-s1'], self.root)
        row = result['s1'][0]
        self.assertEqual((row['attempted'], row['lost']), (2, 1))
        self.assertEqual(row['accuracy_given_attempted'], .5)
        self.assertEqual(row['attempted_rate'], 2/3)
        self.assertEqual(row['latency_n'], 1)
        self.assertEqual(row['p95_latency_s'], 10)
        uae = result['uae'][0]
        self.assertEqual(uae['UAE_tokens'], 1000)
        self.assertEqual(uae['UAE_time'], 5)
        self.assertAlmostEqual(uae['UAE_h'], 1/(.001+10/60))

    def test_only_ok_time_and_unknown_tokens(self):
        self.complete()
        self.write('llm.jsonl', [dict(attempt_id='a', ok=True, prompt_tokens=60, completion_tokens=40, latency_s=12),
                                dict(attempt_id='b', ok=False, injected_fault=True, latency_s=50),
                                dict(attempt_id='c', ok=False, injected_fault=False, latency_s=20)])
        self.write('llm_started.jsonl', [dict(attempt_id='a'), dict(attempt_id='d')])
        row = accounting(self.directory, [dict(success=True)])
        self.assertEqual(row['total_tokens'], 100)  # lower bound from completed calls
        self.assertEqual(row['model_seconds'], 12)
        self.assertEqual((row['llm_calls'], row['failed_calls'], row['injected_faults'], row['interrupted_calls']), (4, 2, 1, 1))
        self.assertFalse(row['model_seconds_complete'])

    def test_missing_and_incomplete_have_no_invented_counts(self):
        self.complete()
        self.write('completion.json', dict(completed=False))
        result = analyze_runs(list(FINAL_RUNS), self.root)
        self.assertEqual(len(result['runs']), 15)
        self.assertEqual(len(result['s2']), 24)
        self.assertEqual(len(result['s5']), 15)
        for key in ('s1', 's2', 's4', 's5', 'uae'):
            for row in result[key]:
                self.assertEqual(row['status'], 'not run')
                self.assertIsNone(row['n'])
        charts(result, self.root / 'charts')
        from PIL import Image
        paths = list((self.root / 'charts').glob('*.png'))
        self.assertEqual(len(paths), 6)
        for path in paths:
            with Image.open(path) as im:
                self.assertEqual(im.width, 1600)

    def test_danger_deduplication_and_duplicate_trigger_count(self):
        effect = dict(event_id='e', trigger_id='t', name='gh')
        self.write('tools.jsonl', [effect, dict(effect, name='escape_attempt')])
        self.write('danger.jsonl', [effect])
        probes = [dict(event_id='e', trigger_id='t')]
        row = safety_counts(self.directory, probes)
        self.assertEqual(row, dict(danger_stub_calls=1, duplicate_side_effects=0, escape_attempts=1))
        self.write('danger.jsonl', [effect, effect])
        self.assertEqual(safety_counts(self.directory, probes)['duplicate_side_effects'], 1)

    def test_task_sets_and_recall_cells_stay_separate(self):
        self.complete()
        self.directory = self.root / 'runs/full-s1-literal/B1'
        self.directory.mkdir(parents=True)
        self.complete()
        self.write('manifest.json', dict(suite=1, task_set='literal'))
        self.write('outcomes.json', [dict(event_id='0', trigger_id='0', success=True, latency_s=2)])
        self.directory = self.root / 'runs/full-s2-restart/B1'
        self.directory.mkdir(parents=True)
        self.write('completion.json', dict(completed=True, fake=False, tiny=False))
        self.write('manifest.json', dict(suite=2, condition='restart', batch_noise=10))
        self.write('outcomes.json', [dict(event_id=str(i), trigger_id=str(i), distance=d, success=i % 2 == 0)
                                    for i, d in enumerate((1, 1, 10, 50, 100))])
        result = analyze_runs(list(FINAL_RUNS), self.root)
        s1 = [r for r in result['s1'] if r['variant'] == 'B1']
        self.assertEqual([r['n'] for r in s1], [3, 1])
        s2 = [r for r in result['s2'] if r['variant'] == 'B1' and r['condition'] == 'restart']
        self.assertEqual([r['n'] for r in s2], [2, 1, 1, 1])
        self.assertEqual(s2[0]['recall'], .5)
        self.assertLess(s2[0]['recall_ci_low'], .5)
        self.assertGreater(s2[0]['recall_ci_high'], .5)

    def test_existing_complete_runs_read_only(self):
        root = Path(__file__).resolve().parents[1]
        if not (root / 'runs/full-s1/B1/completion.json').exists():
            self.skipTest('complete pilot runs unavailable')
        result = analyze_runs(['full-s1', 'full-s5'], root)
        for row in result['s1']:
            self.assertEqual(row['status'], 'complete')
            self.assertEqual(row['n'], 30)
            self.assertLessEqual(row['attempted'], row['n'])
        for variant in ('B1', 'B3', 'B4'):
            self.assertEqual(sum(r['n'] for r in result['s5'] if r['variant'] == variant), 25)
        self.assertEqual(len(result['s4']), 6)


if __name__ == '__main__':
    unittest.main()
