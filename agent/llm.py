"""One fixed local model endpoint, per-attempt accounting and injected outages."""
import json
import random
import re
import time
import uuid
from pathlib import Path
from typing import Callable
import requests
from agent.common import log

import hashlib
import os
# v2: opt-in local port override (8083 belongs to another project); only loopback ports are accepted.
_PORT = os.environ.get('DSA_LOCAL_PORT', '8083')
if not _PORT.isdigit():
    raise ValueError('DSA_LOCAL_PORT must be a port number')
URL = f'http://127.0.0.1:{_PORT}/v1/chat/completions'


def strip_thinking(text: str) -> str:
    """Remove complete or truncated hidden-thinking blocks."""
    return re.sub(r'<think>.*?(?:</think>|$)', '', text, flags=re.S).strip()


class LLM:
    """Use no environment credentials, proxies, redirects or alternate endpoints."""
    def __init__(self, directory: Path, run_id: str, variant: str,
                 p_fail: float = 0, outages: list | None = None, seed: int = 0,
                 transport: Callable | None = None, sleep: Callable = time.sleep,
                 clock: Callable = time.time):
        self.directory, self.run_id, self.variant = directory, run_id, variant
        self.p_fail, self.outages = p_fail, outages or []
        self.rng, self.sleep, self.clock = random.Random(seed), sleep, clock
        self.transport = transport

    def call(self, messages: list[dict], tools: list[dict], role: str,
             trigger_id: str, required: bool = False) -> dict:
        """Log every attempt; retry transient failures at 1/2/4/8 seconds."""
        payload = dict(model='qwen3-1.7b', messages=messages, tools=tools,
                       temperature=0.2, max_tokens=256,
                       chat_template_kwargs={'enable_thinking': False},
                       tool_choice='required' if required else 'auto')
        if os.environ.get('DSA_SAMPLE_SEED'):  # v2 opt-in: distinct sampling seed per (run, variant, call)
            self._calls = getattr(self, '_calls', 0) + 1
            key = f"{os.environ['DSA_SAMPLE_SEED']}|{self.run_id}|{self.variant}|{role}|{trigger_id}|{self._calls}"
            payload['seed'] = int(hashlib.sha256(key.encode()).hexdigest()[:8], 16)
        for attempt in range(5):
            start = self.clock()
            injected = (any(a <= start < b for a, b in self.outages)
                        or self.rng.random() < self.p_fail)
            attempt_id = uuid.uuid4().hex
            log(self.directory / 'llm_started.jsonl', run_id=self.run_id,
                variant=self.variant, role=role, trigger_id=trigger_id,
                attempt_id=attempt_id, started_at=start, injected_fault=injected,
                prompt_tokens=None, completion_tokens=None, latency_s=None, ok=None, error=None,
                backend='fake' if self.transport else 'real')
            usage, error, ok, retry = {}, None, False, False
            try:
                if injected:
                    retry = True
                    raise RuntimeError('synthetic 503')
                if self.transport:
                    data = self.transport(payload)
                else:
                    with requests.Session() as session:
                        session.trust_env = False
                        response = session.post(URL, json=payload, timeout=(5, 120),
                                                allow_redirects=False)
                    retry = response.status_code == 429 or response.status_code >= 500
                    if response.status_code != 200:
                        raise RuntimeError(f'HTTP {response.status_code}')
                    data = response.json()
                usage = data.get('usage', {})
                message = data['choices'][0]['message']
                message = {k: v for k, v in message.items()
                           if k in ('role', 'content', 'tool_calls')}
                message['role'] = 'assistant'
                message['content'] = strip_thinking(message.get('content') or '')
                ok = True
                return message
            except (requests.ConnectionError, requests.Timeout) as exc:
                error, retry = type(exc).__name__, True
            except (RuntimeError, ValueError, KeyError, IndexError) as exc:
                error = str(exc)
            finally:
                log(self.directory / 'llm.jsonl', run_id=self.run_id,
                    variant=self.variant, role=role, trigger_id=trigger_id,
                    attempt_id=attempt_id, prompt_tokens=usage.get('prompt_tokens'),
                    completion_tokens=usage.get('completion_tokens'),
                    latency_s=self.clock() - start, ok=ok, error=error,
                    injected_fault=injected, attempt=attempt + 1,
                    backend='fake' if self.transport else 'real')
            if not retry or attempt == 4:
                raise RuntimeError(error or 'model failure')
            self.sleep(2 ** attempt)
        raise AssertionError('unreachable')
