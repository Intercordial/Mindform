# The Mindform habitat: one container holds the body (bind-mounted at /mind) and its modules.
# /opt/mindform is the stable part: the launcher, the console and a factory copy of the body's code.
FROM node:22-bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      git python3 python3-websockets ca-certificates curl ripgrep procps tzdata less jq sudo util-linux \
 && rm -rf /var/lib/apt/lists/*

ARG CLAUDE_CODE_VERSION=2.1.331
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} && npm cache clean --force

COPY system/launcher.py system/console.py system/entry.sh /opt/mindform/
COPY system/host /usr/local/bin/host
COPY body/kernel /opt/mindform/factory/kernel
COPY body/lib /opt/mindform/factory/lib
COPY body/modules /opt/mindform/factory/modules
COPY body/bin /opt/mindform/factory/bin

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    DISABLE_AUTOUPDATER=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
WORKDIR /mind
ENTRYPOINT ["/opt/mindform/entry.sh"]
