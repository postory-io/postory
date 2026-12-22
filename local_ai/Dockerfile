# Postory's local AI bridge: the Claude Code, Codex, Grok Build and Antigravity CLIs (pinned) behind a Python HTTP
# server.
# Built on each server, never published as an image.
FROM node:22-bookworm-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

RUN npm install -g @anthropic-ai/claude-code@2.1.354 @openai/codex@0.177.4 \
    && npm cache clean --force

# Grok Build and Antigravity (agy): pinned binaries for this computer's architecture, each checked by its digest.
ARG TARGETARCH
COPY install_clis.py /tmp/install_clis.py
RUN python3 /tmp/install_clis.py "$TARGETARCH" && rm /tmp/install_clis.py

COPY requirements.txt /opt/ai-bridge/requirements.txt
RUN python3 -m venv /opt/ai-bridge/venv \
    && /opt/ai-bridge/venv/bin/pip install --no-cache-dir -r /opt/ai-bridge/requirements.txt

COPY bridge /opt/ai-bridge/bridge

# The bridge and its CLIs run as the image's `node` user (1000), never root. An empty volume takes /auth's owner from
# here; one an earlier image wrote as root is given to it by the compose file's ai-bridge-init.
RUN install -d -o node -g node -m 700 /auth

# Logins live in the mounted /auth volume; HOME and each call's throwaway directory live in /tmp.
ENV PATH="/opt/ai-bridge/venv/bin:$PATH" \
    LOCAL_AI_HOST=0.0.0.0 \
    LOCAL_AI_PORT=8765 \
    LOCAL_AI_WORK_DIR=/tmp \
    CLAUDE_CONFIG_DIR=/auth/claude \
    CODEX_HOME=/auth/codex \
    GROK_HOME=/auth/grok \
    LOCAL_AI_GEMINI_HOME=/auth/gemini \
    HOME=/tmp/home \
    DISABLE_AUTOUPDATER=1 \
    PYTHONUNBUFFERED=1

WORKDIR /opt/ai-bridge
USER node
EXPOSE 8765
ENTRYPOINT ["tini", "--"]
CMD ["python3", "-m", "bridge.server"]
