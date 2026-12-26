# Your own AI subscription

The chat, posts, pictures and video can run on your own Claude, ChatGPT, Grok or Gemini subscription instead of an API
key. A small container holds the providers' official command-line apps; only this server's back end can call it, with a
secret `setup.sh` made.

> [!WARNING]
> Using a subscription outside the provider's own apps may go against its terms, and your account could be suspended or banned. Check your provider's current rules first. If in doubt, use an API key or a local model.

| subscription | what it needs | chat and posts | web search | pictures | video |
|---|---|---|---|---|---|
| Claude | Claude Pro or Max | yes | yes | — | — |
| ChatGPT | ChatGPT Plus or Pro | yes | yes | yes | — |
| Grok | SuperGrok or X Premium+ | yes | — | yes | yes |
| Gemini | a Google AI plan; pictures need Pro or higher | yes | — | yes | — |

1. Put `COMPOSE_PROFILES=subscriptions` in `.env` and run `docker compose up -d --build`.
2. Sign in as the owner, open **Settings → General → Local AI** and turn on what you have.
3. **Connect account** opens the provider's page; follow it. The login stays in the `ai-auth` volume.
4. Choose a subscription model in the chat or picture menu. Nothing moves to a subscription by itself, and a
   subscription at its limit never turns into a paid call.

Only the owner's account may use them: they are one person's logins. Everything else keeps using your API keys.

## Ollama: models you run yourself

Chat, writing and editing posts can also run on any model your own [Ollama](https://ollama.com) server runs — on this
machine or another — with no subscription and no bridge. Text only: pictures and video stay on your API keys.

1. On the machine with Ollama, pull a model that can call tools (the agent needs them), e.g. `ollama pull qwen3:14b`.
   Give Ollama a context of at least 32k tokens (`OLLAMA_CONTEXT_LENGTH=32768`); on Linux let the containers reach it
   (`OLLAMA_HOST=0.0.0.0`).
2. As the owner, open **Settings → General → Local AI**, turn on **Ollama** and give its address:
   `http://host.docker.internal:11434` for this machine (the default), or another server's `http(s)://host:port`.
3. **Check server**, tick the models to offer in your menus, **Save**, and pick one in the chat's model menu.

A model stays in memory for 5 minutes after its last call, Ollama's default. Where memory allows, set
`OLLAMA_KEEP_ALIVE=30m` on the Ollama server so the first message after a pause does not wait for it to load.

A server behind a key: set `OLLAMA_URL` and `OLLAMA_API_KEY` in `.env`; the key is sent only to that address and is
never stored in the database. Ollama's own cloud (`https://ollama.com`) is not supported yet.
