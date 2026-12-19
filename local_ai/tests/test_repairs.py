"""Approved subscription review regressions; no network or model calls."""
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import test_bridge as base
from bridge.common import (NULL_REPAIR_MAX_VALIDATIONS, BridgeError, Call, ClientGone, ImageRequest, Request, clean_env,
                           drop_null_optionals, stub_command)


class SubscriptionAuth(base.BridgeTest):
    def test_cold_auth_rejects_non_subscription_every_route(self):
        cases = [('claude', {'claude_logged_in': False}),
                 ('claude', {'claude_auth': 'api_key'}), ('claude', {'claude_api': 'bedrock'}),
                 ('claude', {'claude_logged_in': 1}), ('claude', {'claude_api': None}),
                 ('codex', {'codex_logged_in': False}), ('codex', {'codex_auth': 'apiKey'}),
                 ('codex', {'codex_auth': 'unknown'})]
        able = {'/generate': 'chat', '/search': 'search', '/image': 'image'}
        for provider, state in cases:
            for route in ('/generate', '/search', '/image'):
                if provider not in self.bridge.settings.able(able[route]):
                    continue
                with self.subTest(provider=provider, state=state, route=route):
                    self.state(state)
                    self.bridge.board.forget(provider)
                    if route == '/generate':
                        status, lines = self.generate(provider=provider, messages=self.say('text'))
                        error = lines[-1]
                    else:
                        status, data = self.post(route, {'provider': provider, 'query': 'q', 'prompt': 'SCENARIO:draw'})
                        error = json.loads(data)['error']
                    self.assertEqual(status, 200)
                    self.assertEqual(error.get('code'), 'logged_out')
                    self.assertEqual(self.calls(), [])

    def test_expired_ready_is_rechecked_and_limits_preserved(self):
        self.generate(provider='codex', messages=self.say('text'))
        self.state({'codex_limited': True})
        self.bridge.settings.status_ttl = 0
        _, lines = self.generate(provider='codex', messages=self.say('text'))
        self.assertEqual(lines[-1].get('code'), 'limited')
        self.assertEqual(len(self.calls()), 1)

    def test_cold_probe_and_check_lock_share_request_deadline(self):
        self.state({'auth_delay': 2})
        started = time.monotonic()
        _, lines = self.generate(provider='claude', timeout=.15, messages=self.say('text'))
        self.assertLess(time.monotonic() - started, .65)
        self.assertEqual(lines[-1]['type'], 'error')
        self.assertEqual(self.calls(), [])
        lock = self.bridge.board.check_locks['codex']
        lock.acquire()
        try:
            started = time.monotonic()
            _, lines = self.generate(provider='codex', timeout=.15, messages=self.say('text'))
            self.assertLess(time.monotonic() - started, .65)
            self.assertEqual(lines[-1]['type'], 'error')
            self.assertEqual(self.calls(), [])
        finally:
            lock.release()


class NamesAndTimeouts(base.BridgeTest):
    def test_long_names_alias_collision_and_replay(self):
        long = 'a' * 64
        collision = long[:43] + '_' + hashlib.sha256((long + ':0').encode()).hexdigest()[:10]
        names = [long, collision, 'a' * 63 + 'b', 'tool_0']
        schema = {'type': 'object', 'properties': {'x': {'type': ['null', 'string']}}}
        tools = [{'name': n, 'input_schema': schema} for n in names]
        status, lines = self.generate(provider='claude', tools=tools, messages=self.say('longtool'))
        self.assertEqual(status, 200)
        done = lines[-1]
        self.assertEqual([t['name'] for t in done['tool_calls']], names)
        self.assertEqual([t['id'] for t in done['tool_calls']], ['long_' + str(i) for i in range(4)])
        self.assertTrue(all(t['args'] == {'x': None} for t in done['tool_calls']))
        recorded = self.calls()[-1]
        aliases = [t['name'] for t in recorded['tools']]
        self.assertEqual(len(set(aliases)), len(names))
        self.assertTrue(all(len('mcp__adk__' + a) <= 64 for a in aliases))
        self.assertTrue(all(t['inputSchema'] == schema for t in recorded['tools']))
        history = self.say('text') + [{'role': 'model', 'parts': [dict(t, type='tool_call') for t in done['tool_calls']]}]
        self.generate(provider='claude', tools=tools, messages=history)
        content = json.dumps(self.calls()[-1]['content'])
        self.assertTrue(all(n in content for n in names))
        self.assertEqual(self.generate(provider='codex', tools=tools, messages=self.say('text'))[0], 200)
        enum = self.calls()[-1]['schema']['properties']['tool_calls']['items']['properties']['tool']['enum']
        self.assertEqual(enum, names)
        self.assertEqual(self.generate(provider='claude', tools=[{'name': 'a' * 65}], messages=self.say('text'))[0], 400)

    def test_nonfinite_timeouts_are_typed_400_without_cli(self):
        for timeout in (float('nan'), float('inf'), -float('inf')):
            for route in ('/generate', '/search', '/image'):
                with self.subTest(route=route, timeout=timeout):
                    body = {'provider': 'codex', 'timeout': timeout, 'messages': self.say('text'),
                            'prompt': 'SCENARIO:draw', 'query': 'q'}
                    status, data = self.post(route, body)
                    self.assertEqual(status, 400)
                    error = json.loads(data)
                    self.assertEqual(error.get('error', error)['code'], 'bad_request')
        self.assertEqual(self.calls(), [])

    def test_mcp_stub_runs_with_server_interpreter(self):
        path = os.path.join(self.dir, 'stub-tools.json')
        offered = [{'name': 'safe', 'description': 'No action', 'inputSchema': {'type': 'object'}}]
        with open(path, 'w') as stream:
            json.dump(offered, stream)
        wire = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}) + '\n'
        result = subprocess.run(stub_command(path), input=wire, text=True, capture_output=True,
                                env=clean_env(), timeout=2, check=True)
        self.assertEqual(json.loads(result.stdout)['result']['tools'], offered)

    def test_fractional_timeouts_and_caps_unchanged(self):
        settings = self.bridge.settings
        for timeout, expected in ((.25, .25), (10000, settings.max_timeout)):
            self.assertEqual(Request({'provider': 'codex', 'messages': self.say('text'),
                                      'timeout': timeout}, settings).timeout, expected)
            self.assertEqual(ImageRequest({'prompt': 'x', 'timeout': timeout}, settings).timeout, expected)
        status, _ = self.post('/search', {'provider': 'claude', 'query': 'SCENARIO:search', 'timeout': .25})
        self.assertEqual(status, 200)

    def test_structured_root_and_nested_null_are_validated_without_loss(self):
        self.state({'codex_output': '{"value":null}'})
        _, lines = self.generate(provider='codex', output_schema={'type': 'null'}, messages=self.say('text'))
        self.assertEqual(lines[-1]['type'], 'done')
        self.assertEqual(lines[-1]['text'], 'null')
        self.assertIsNone(lines[-1]['structured'])
        _, lines = self.generate(provider='claude', output_schema={'type': 'null'}, messages=self.say('text'))
        self.assertEqual(lines[-1]['type'], 'done')
        self.assertEqual(lines[-1]['text'], 'null')
        self.state({'codex_output': '{"allowed":null,"synthetic":null}'})
        schema = {'type': 'object', 'properties': {
            'allowed': {'type': ['null', 'string']}, 'synthetic': {'type': 'string'}}}
        _, lines = self.generate(provider='codex', output_schema=schema, messages=self.say('text'))
        self.assertEqual(lines[-1]['structured'], {'allowed': None})

    def test_schema_loose_fallback_validates_original(self):
        schema = {'type': 'object', 'additionalProperties': {'type': 'integer'}}
        _, lines = self.generate(provider='codex', output_schema=schema, messages=self.say('text'))
        self.assertEqual(lines[-1]['code'], 'failed')  # fake says Hello, not a valid structured object
        schema = {'type': 'object', 'additionalProperties': True}
        # A free-form schema preserves null rather than applying the strict-schema optional conversion.
        self.assertEqual(drop_null_optionals({'any': None}, schema), {'any': None})


class NullUnions(unittest.TestCase):
    def test_preserves_original_valid_nullable_discriminator_and_refs(self):
        schema = {'$defs': {'N': {'type': 'null'}}, 'oneOf': [
            {'type': 'object', 'properties': {'kind': {'const': 'a'}, 'x': {'type': 'string'}}, 'required': ['kind']},
            {'type': 'object', 'properties': {'kind': {'const': 'b'}, 'x': {'$ref': '#/$defs/N'}},
             'required': ['kind', 'x']} ]}
        value = {'kind': 'b', 'x': None}
        self.assertEqual(drop_null_optionals(value, schema), value)
        self.assertEqual(drop_null_optionals({'kind': 'a', 'x': None}, schema), {'kind': 'a'})

    def test_multiple_synthetic_nulls_can_switch_union_branch(self):
        schema = {'oneOf': [
            {'properties': {'kind': {'const': 'a'}, 'x': {'type': 'string'}, 'y': {'type': 'string'}},
             'required': ['kind']},
            {'properties': {'kind': {'const': 'b'}, 'x': {'type': 'null'}, 'y': {'type': 'null'}},
             'required': ['kind', 'x', 'y']}]}
        self.assertEqual(drop_null_optionals({'kind': 'a', 'x': None, 'y': None}, schema), {'kind': 'a'})

    def test_nested_allof_ambiguous_freeform_and_escaped_ref(self):
        schema = {'type': 'object', '$defs': {'a/b': {'type': 'object', 'properties': {
            'nullable': {'type': ['string', 'null']}, 'remove': {'type': 'string'}}}},
            'properties': {'rows': {'type': 'array', 'items': {'$ref': '#/$defs/a~1b'}},
                           'free': {'type': 'object', 'additionalProperties': True}},
            'allOf': [{'properties': {'must': {'type': 'null'}}, 'required': ['must']},
                      {'properties': {'must': {'type': 'null'}}}]}
        value = {'must': None, 'rows': [{'nullable': None, 'remove': None}], 'free': {'x': None}}
        self.assertEqual(drop_null_optionals(value, schema), {
            'must': None, 'rows': [{'nullable': None}], 'free': {'x': None}})
        ambiguous = {'anyOf': [{'properties': {'x': {'type': 'null'}}}, {'properties': {'x': {'type': 'string'}}}]}
        self.assertEqual(drop_null_optionals({'x': None}, ambiguous), {'x': None})


class BoundedNullRepair(unittest.TestCase):
    def test_many_nulls_with_unrelated_violation_are_bounded_in_subprocess(self):
        # The old DFS explores 2**30 subsets. Its RED proof is isolated and killed after one second.
        script = """
import json
from bridge.common import drop_null_optionals, schema_validator
schema = {"type": "object", "properties": {
    **{f"a{i}": {"type": "string"} for i in range(30)},
    "n": {"type": "integer", "minimum": 1}}, "required": ["n"]}
value = {"n": 0, **{f"a{i}": None for i in range(30)}}
result = drop_null_optionals(value, schema)
assert not schema_validator(schema).is_valid(result)
print(json.dumps(result))
"""
        env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        try:
            result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True,
                                    env=env, timeout=1, check=True)
        except subprocess.TimeoutExpired:
            self.fail('Optional-null normalization exceeded its isolated one-second limit.')
        self.assertEqual(json.loads(result.stdout), {'n': 0})

    def test_normalization_checks_disconnect_and_deadline_during_work(self):
        schema = {'type': 'object', 'properties': {f'a{i}': {'type': 'string'} for i in range(30)}}
        value = {f'a{i}': None for i in range(30)}
        calls = []

        def disconnected():
            calls.append(None)
            if len(calls) == 4:
                raise ClientGone()

        with self.assertRaises(ClientGone):
            drop_null_optionals(value, schema, check=disconnected)
        self.assertEqual(len(calls), 4)
        call = Call(1)
        checks = []

        def expired_during_work():
            checks.append(None)
            if len(checks) == 4:
                call.deadline = time.monotonic() - 1
            call.check()

        with self.assertRaises(BridgeError) as caught:
            drop_null_optionals(value, schema, check=expired_during_work)
        self.assertEqual(caught.exception.code, 'failed')
        self.assertEqual(len(checks), 4)

    def test_union_normalization_preserves_more_allowed_nulls(self):
        schema = {'anyOf': [
            {'properties': {'x': {'type': 'string'}, 'y': {'type': 'string'}}},
            {'properties': {'x': {'type': 'null'}, 'y': {'type': 'string'}}}]}
        self.assertEqual(drop_null_optionals({'x': None, 'y': None}, schema), {'x': None})

    def test_nested_alternative_work_has_shared_validation_budget(self):
        schema = {'anyOf': [{'properties': {'x': {'const': i}}}
                            for i in range(NULL_REPAIR_MAX_VALIDATIONS + 1)]}
        with self.assertRaises(BridgeError) as caught:
            drop_null_optionals({'x': None}, schema)
        self.assertEqual(caught.exception.code, 'failed')

    def test_many_independent_unions_are_normalized_without_subset_search(self):
        branch = {'anyOf': [
            {'properties': {'kind': {'const': 'a'}, 'x': {'type': 'string'}}, 'required': ['kind']},
            {'properties': {'kind': {'const': 'b'}, 'x': {'type': 'null'}, 'y': {'type': 'string'}},
             'required': ['kind', 'x']}]}
        schema = {'type': 'array', 'items': branch}
        value = [{'kind': 'b', 'x': None, 'y': None} for _ in range(30)]
        self.assertEqual(drop_null_optionals(value, schema), [{'kind': 'b', 'x': None} for _ in range(30)])


class BoundedSchemaHTTP(base.BridgeTest):
    concurrency = '1'

    def test_unrelated_invalid_answer_fails_quickly_and_releases_slot(self):
        self.bridge.settings.work_dir = self.dir
        schema = {'type': 'object', 'properties': {
            **{f'a{i}': {'type': 'string'} for i in range(30)},
            'n': {'type': 'integer', 'minimum': 1}}, 'required': ['n']}
        self.state({'codex_output': json.dumps({'n': 0, **{f'a{i}': None for i in range(30)}})})
        started = time.monotonic()
        _, lines = self.generate(provider='codex', timeout=1, output_schema=schema, messages=self.say('text'))
        self.assertEqual(lines[-1]['code'], 'failed')
        self.assertLess(time.monotonic() - started, 1)
        self.assertTrue(self.bridge.slots['codex'].acquire(timeout=.2))
        self.bridge.slots['codex'].release()
        self.assertFalse(any(n.startswith('ai-bridge-') for n in os.listdir(self.dir)))


class Cancellation(base.BridgeTest):
    concurrency = '1'

    def raw_request(self, scenario, timeout):
        sock = socket.create_connection(('127.0.0.1', self.port))
        body = json.dumps({'provider': 'claude', 'stream': True, 'timeout': timeout,
                           'messages': self.say(scenario)}).encode()
        sock.sendall(b'POST /generate HTTP/1.1\r\nHost: local\r\nX-Postory-Local-AI: 1\r\nContent-Length: '
                     + str(len(body)).encode() + b'\r\n\r\n' + body)
        return sock

    def test_nonreading_stream_releases_group_workdir_and_slot(self):
        self.bridge.settings.work_dir = self.dir
        # Warm auth so the tiny deadline measures the output path itself.
        self.post('/status', {})
        sock = self.raw_request('flood', .15)
        try:
            cli, child = self.pid('cli.pid'), self.pid('child.pid')
            time.sleep(.6)
            self.assertTrue(self.wait_dead(cli, .2))
            self.assertTrue(self.wait_dead(child, .2))
            self.assertTrue(self.bridge.slots['claude'].acquire(blocking=False))
            self.bridge.slots['claude'].release()
            self.assertFalse(any(n.startswith('ai-bridge-') for n in os.listdir(self.dir)))
        finally:
            sock.close()

    def test_disconnected_waiter_never_executes(self):
        self.bridge.slots['claude'].acquire()
        sock = self.raw_request('text', .2)
        time.sleep(.04)
        sock.close()
        time.sleep(.3)
        self.bridge.slots['claude'].release()
        time.sleep(.15)
        self.assertEqual(self.calls(), [])

    def test_body_read_has_finite_deadline(self):
        with patch('bridge.server.BODY_READ_TIMEOUT', .1, create=True):
            sock = socket.create_connection(('127.0.0.1', self.port))
            sock.settimeout(.6)
            sock.sendall(b'POST /generate HTTP/1.1\r\nHost: local\r\nX-Postory-Local-AI: 1\r\nContent-Length: 100\r\n\r\n{')
            try:
                reply = sock.recv(4096)
                self.assertIn(b'408', reply)
            finally:
                sock.close()
        self.assertEqual(self.calls(), [])


    def test_slow_headers_have_absolute_deadline(self):
        with patch('bridge.server.BODY_READ_TIMEOUT', .1):
            sock = socket.create_connection(('127.0.0.1', self.port))
            sock.settimeout(.6)
            sock.sendall(b'POST /generate HTTP/1.1\r\nHost: local\r\nX-Postory-')
            started = time.monotonic()
            try:
                sock.recv(4096)
                self.assertLess(time.monotonic() - started, .5)
            finally:
                sock.close()
        self.assertEqual(self.calls(), [])
