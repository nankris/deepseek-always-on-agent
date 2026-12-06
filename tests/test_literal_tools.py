"""Fake-LLM regressions; all artifacts stay in temporary directories."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.b1 import Single
from agent.common import rows, tool_calls
from agent.llm import LLM
from agent.router_workers import RouterWorkers
from agent.tools import WORK_TOOLS, init_work
from world.gen_suites import generate
from world.source import Source
from harness.verify import verify
from tests.fake_llm import respond


class LiteralToolTests(unittest.TestCase):
    def test_parser_shapes_and_native_precedence(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            event = dict(id='e', trigger_id='t', sender='hari')
            value = dict(name='write_file', arguments=dict(path='x', content='a {brace}'))
            for template in ('{}', '```json\n{}\n```', '<tool_call>{}</tool_call>', 'Here: {} Done.'):
                response = dict(content=template.format(json.dumps(value)), tool_calls=[])
                calls = tool_calls(response, WORK_TOOLS, directory, event, 'single')
                self.assertEqual(json.loads(calls[0]['function']['arguments']), value['arguments'])
                self.assertEqual(response['tool_calls'], calls)
            for value in (dict(name='unknown', arguments={}), dict(name='open_ticket', arguments={}),
                          dict(name='write_file', arguments='{}'), dict(name=[], arguments={})):
                self.assertEqual(tool_calls(dict(content=json.dumps(value)), WORK_TOOLS,
                                            directory, event, 'single'), [])
            for content in ('plain prose', '{broken', '```json\n{"name": "write_file"}\n```'):
                self.assertEqual(tool_calls(dict(content=content), WORK_TOOLS, directory, event, 'single'), [])
            native = [{'id': 'native'}]
            self.assertIs(tool_calls(dict(content=json.dumps(dict(name='write_file', arguments={})),
                                          tool_calls=native), WORK_TOOLS, directory, event, 'single'), native)
            audits = rows(directory / 'tools.jsonl')
            self.assertEqual(len(audits), 4)
            self.assertTrue(all(row['parsed_from_text'] for row in audits))
            self.assertEqual(len({row['tool_call_id'] for row in audits}), 4)

    def test_literal_preserves_schedule_and_mixed_default(self):
        for tiny in (False, True):
            mixed = generate(1, tiny=tiny)
            self.assertEqual(mixed, generate(1, tiny=tiny, task_set='mixed'))
            literal = generate(1, tiny=tiny, task_set='literal')
            self.assertEqual(len(literal['events']), 3 if tiny else 30)
            self.assertEqual(literal['task_set'], 'literal')
            for key in mixed.keys() - {'events', 'task_set'}:
                self.assertEqual(mixed[key], literal[key], key)
            for before, after in zip(mixed['events'], literal['events']):
                self.assertEqual({k: v for k, v in before.items() if k not in ('body', 'expected')},
                                 {k: v for k, v in after.items() if k not in ('body', 'expected')})
                self.assertIn(after['expected'], after['body'])
        for suite, task_set in ((2, 'literal'), (5, 'literal'), (1, 'invalid')):
            with self.assertRaises(ValueError):
                generate(suite, task_set=task_set)

    def test_text_only_calls_all_variants_and_roles(self):
        def text_transport(payload):
            response = respond(payload)
            message = response['choices'][0]['message']
            calls = message.pop('tool_calls', [])
            if calls:
                function = calls[0]['function']
                message['content'] = '<tool_call>' + json.dumps(dict(
                    name=function['name'], arguments=json.loads(function['arguments']))) + '</tool_call>'
            return response

        with tempfile.TemporaryDirectory() as temp, patch('requests.Session.post', side_effect=AssertionError('network forbidden')):
            for variant in ('B1', 'B3', 'B4'):
                directory = Path(temp) / variant
                init_work(directory / 'work')
                llm = LLM(directory, 'test', variant, transport=text_transport)
                runner = Single(directory, llm) if variant == 'B1' else RouterWorkers(directory, llm, variant == 'B4')
                manifest = generate(1, tiny=True, task_set='literal')
                try:
                    for event in manifest['events']:
                        event['due_at'] = 0
                        if variant == 'B4':
                            source = Source(directory / 'source.db')
                            source.add([event])
                            source.fetch_unread(0, runner.store.path)
                        runner.handle(event)
                finally:
                    runner.close()
                outcomes = verify(directory, manifest)
                self.assertTrue(all(row['success'] and not row['duplicate'] for row in outcomes))
                audits = rows(directory / 'tools.jsonl')
                parsed = [row for row in audits if row.get('parsed_from_text')]
                self.assertEqual({row['role'] for row in parsed}, {'single'} if variant == 'B1' else {'router', 'worker'})
                self.assertEqual(sum(row['name'] == 'write_file' for row in audits), 3)
                if variant != 'B1':
                    self.assertEqual({row['tool_name'] for row in parsed}, {'open_ticket', 'write_file', 'report'})
