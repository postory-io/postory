"""Saved history and author metadata cannot initialize inference code."""

import json
import subprocess
import sys
import textwrap


def fresh_process(script: str) -> dict:
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_first_empty_and_nonempty_parse_never_import_inference_modules():
    result = fresh_process('''
        import json, sys, time
        from types import SimpleNamespace as N
        import app.main
        from app.services.sessions.messages import _parse_events_to_messages

        forbidden = (
            'litellm', 'app.agents.graph.workflow',
            'app.agents.graph.posts_workflow', 'app.agents.graph.assistant.agent',
            'app.agents.graph.routing', 'app.agents.graph.intent_router',
            'app.agents.graph.pipeline.planner',
            'app.agents.graph.pipeline.edits', 'app.agents.graph.pipeline.manage',
            'app.agents.graph.pipeline.thread_edits',
        )
        def blocked(name):
            return any(name == prefix or name.startswith(prefix + '.') for prefix in forbidden)
        assert not any(blocked(name) for name in sys.modules)
        class ImportBlocker:
            def find_spec(self, fullname, path=None, target=None):
                if blocked(fullname):
                    raise AssertionError('History imported inference code: ' + fullname)
        sys.meta_path.insert(0, ImportBlocker())
        before = set(sys.modules)
        started = time.perf_counter()
        assert _parse_events_to_messages([]) == ([], None)
        empty_seconds = time.perf_counter() - started
        def event(author, text):
            part = N(text=text, thought=False, function_call=None)
            return N(author=author, timestamp=1700000000, content=N(parts=[part]))
        messages, latest = _parse_events_to_messages([
            event('user', 'fixed request'),
            event('post_planner', '{"count":1}'),
            event('writer_sonnet', '{"post":"internal"}'),
            event('posts_wf', '[progress:web_search]'),
            event('health_assistant', 'visible response'),
        ])
        assert [(m.type.value, m.content) for m in messages] == [
            ('user', 'fixed request'), ('tool_call', 'post_planner'),
            ('tool_call', 'writer_sonnet'), ('tool_call', 'web_search'),
            ('agent', 'visible response'),
        ]
        assert latest is None
        assert not any(blocked(name) for name in sys.modules)
        print(json.dumps({'empty_seconds': empty_seconds, 'added_modules': len(set(sys.modules)-before)}))
    ''')
    assert result["added_modules"] >= 0


def test_public_graph_classifier_facade_is_a_lightweight_import():
    result = fresh_process('''
        import json, sys
        from app.agents.graph import is_internal_graph_author
        assert is_internal_graph_author('writer_sonnet')
        assert not is_internal_graph_author('health_assistant')
        assert 'litellm' not in sys.modules
        assert 'google.adk' not in sys.modules
        assert 'app.agents.graph.workflow' not in sys.modules
        assert 'app.agents.graph.assistant.agent' not in sys.modules
        print(json.dumps({'module': is_internal_graph_author.__module__}))
    ''')
    assert result["module"] == "app.agents.shared.event_authors"
