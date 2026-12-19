"""Creating a chat and sending its first turn cannot import an LLM client.

The agent turn runs on the turn worker (`app.turn_worker`), so a web worker needs no
litellm on the create/send path. `post_embeddings` imports litellm at module
level (seconds on a fresh uvicorn worker); `session_connection_state` once
reached it through a re-export, so every fresh worker paid it on its first chat
create AND its first send.
"""

import json
import subprocess
import sys
import textwrap


def fresh_process(script: str) -> dict:
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_chat_create_and_send_state_never_import_litellm():
    result = fresh_process('''
        import json, sys, time
        from types import SimpleNamespace as N
        from uuid import uuid4

        import app.main
        from app.schemas.session import CreateSessionRequest, SendMessageRequest
        from app.services.session_connection_state import build_social_connection_state
        from app.services.sessions.create import build_initial_state
        from app.services.sessions.chat import build_turn_state_delta

        assert 'litellm' not in sys.modules, 'app.main imported litellm'

        conn = N(
            id=uuid4(), platform='x', platform_username='someone',
            platform_avatar_url=None, bio='bio', bio_override=None,
            bio_auto_enabled=True, enriched_bio=None, writer_instructions=None,
            voice_matching_enabled=True, verified_type=None,
            posting_language=None, posting_language_at=None, posting_language_source=None,
            voice_profile=None, voice_profile_override='Tone: dry.', voice_profile_auto=False,
        )

        class Query:
            def filter(self, *a, **k): return self
            def limit(self, *a): return self
            def order_by(self, *a): return self
            def __iter__(self): return iter(())
            def first(self): return conn
            def all(self): return [conn]
            def scalar(self): return 12

        class Db:
            def query(self, *a): return Query()
            def get(self, *a): return None  # the paused accounts' user: none paused

        user = N(id=uuid4(), is_admin=False, agent_preferences=None, plan='free',
                 is_paid=False, plan_status=None, trial_ends_at=None)
        db = Db()
        # The skills are read through the skills service, not this double (seeding per defaults' version,
        # the catalog, the always skills and the writing style).
        import app.services.sessions.chat as chat
        import app.services.sessions.turn_skills as turn_skills
        chat.ensure_seeded = lambda db, user_id: None
        turn_skills.skill_catalog = lambda db, user_id, **_: []
        turn_skills.always_skills = lambda db, user_id, *_, **__: []
        turn_skills.writing_style = lambda db, user_id: None

        started = time.perf_counter()
        data = build_social_connection_state(db, conn, user)
        connection_seconds = time.perf_counter() - started
        assert data['voice_profile'] == 'Tone: dry.'

        state = build_initial_state(
            db, CreateSessionRequest(message='an idea', social_connection_id=conn.id),
            user, 'sid',
        )
        assert state['_social_connection_data']['voice_profile'] == 'Tone: dry.'

        delta = build_turn_state_delta(
            db, user, 'sid', N(state={'social_connection_id': str(conn.id)}),
            SendMessageRequest(message='an idea'),
        )
        assert delta['_social_connection_data']['voice_profile'] == 'Tone: dry.'

        assert 'litellm' not in sys.modules, 'the chat create/send state imported litellm'
        print(json.dumps({'connection_seconds': connection_seconds}))
    ''')
    assert result["connection_seconds"] >= 0


def test_customize_post_queues_its_turn_without_the_agent_stack():
    """Customize post queues its turn for the turn worker and waits; the
    site's process never loads the agent runner, the graph or litellm for it."""
    result = fresh_process('''
        import json, sys

        import app.main
        import app.services.sessions.post_customize
        from app.services import agent_error, turn_queue  # its lazy imports
        from app.services.session_connection_state import build_social_connection_state

        loaded = [m for m in ('litellm', 'app.services.agent_runner', 'app.agents.graph.workflow',
                              'google.adk.runners') if m in sys.modules]
        print(json.dumps({'loaded': loaded}))
    ''')
    assert result["loaded"] == []
