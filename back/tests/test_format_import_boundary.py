"""The site's process never loads litellm for Format or post embeddings.

litellm is ~210 MB per process. The API (uvicorn) and celery-worker run no agent turn, so
nothing they serve may import it: the Format routes (the chat card's post accounts, MCP
``format``, ``POST /api/v1/posts/{id}/format``) and post embeddings, which call OpenRouter's
``/embeddings`` over plain HTTP (``openrouter_limit.aembedding``).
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


def test_format_and_embedding_paths_never_import_litellm():
    result = fresh_process('''
        import asyncio, json, sys

        import httpx

        import app.main
        import app.api.routes.v1.post_format
        import app.mcp.format_ops
        import app.services.post_format
        from app.agents.graph import format_post
        from app.config import settings
        from app.services import post_embeddings

        assert 'litellm' not in sys.modules, 'importing the format modules loaded litellm'

        # The chat card's Format reads the post's accounts (no user: no DB read).
        snapshot = {'social_connection_id': 'a1', 'social_connection_platform': 'x',
                    '_social_connection_data': {'platform': 'x'}}
        accounts = format_post._accounts(snapshot, {'id': 'p1', 'post': 'hi'})
        assert [a[0] for a in accounts] == ['a1'], accounts

        # One post embedding, OpenRouter answered by a mock transport.
        settings.environment = 'test'  # never the dev key-limit state (a DB read)
        settings.openrouter_api_key = 'router-key'
        seen = []

        def answer(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200, json={'data': [{'embedding': [0.5] * 1536, 'index': 0}]})

        real_client = httpx.AsyncClient
        httpx.AsyncClient = lambda *a, **k: real_client(*a, transport=httpx.MockTransport(answer), **k)
        assert len(asyncio.run(post_embeddings._aembed(['a post']))[0]) == 1536

        assert 'litellm' not in sys.modules, 'the format/embedding calls loaded litellm'
        expected = [settings.post_embedding_model.removeprefix('openrouter/')]
        print(json.dumps({'models': [body['model'] for body in seen], 'expected': expected}))
    ''')
    assert result["models"] == result["expected"]
