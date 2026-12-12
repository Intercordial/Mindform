# The Mindform habitat: one container holds the body (bind-mounted at /mind) and its modules.
# /opt/mindform is the stable part: the launcher, the console and a factory copy of the body's code (factory/, and
# mindkit/ for the bodies of MindKit).
#
# Pinned: the base image (Node 22.23.5 on Debian 12 "bookworm", by digest), Claude Code, Codex, and the Python the kernel
# needs (3.11 with websockets 10.4, both from bookworm). The other Debian tools take bookworm's current security
# updates. `mindform build` builds it as mindform:<VERSION>-<hash of what goes into it>, or pulls the image CI publishes from it
# (.github/workflows/image.yml: ghcr.io/intercordial/mindform, linux/amd64 and linux/arm64).
ARG NODE_IMAGE=node:22.23.5-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb
FROM ${NODE_IMAGE}

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      'python3=3.11.2-*' 'python3-websockets=10.4-*' \
      git ca-certificates curl ripgrep procps tzdata less jq sudo util-linux \
 && rm -rf /var/lib/apt/lists/*

# the agent substrate; a new version is a decision, not an accident: change it here and note it in CHANGELOG.md
ARG CLAUDE_CODE_VERSION=2.1.331
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} && npm cache clean --force
# the other substrate (`[agent] substrate = "codex"`): the kernel speaks the protocol of this version's `codex app-server`
ARG CODEX_VERSION=0.177.3
RUN npm install -g @openai/codex@${CODEX_VERSION} && npm cache clean --force

COPY system/launcher.py system/console.py system/entry.sh /opt/mindform/
COPY system/host /usr/local/bin/host
COPY VERSION /opt/mindform/VERSION
COPY body/kernel /opt/mindform/factory/kernel
COPY body/lib /opt/mindform/factory/lib
COPY body/modules /opt/mindform/factory/modules
COPY body/bin /opt/mindform/factory/bin
# the side in the body of each body of MindKit (mindkit/<name>/module/; .dockerignore leaves out the front ends): the
# launcher puts back from here the modules of those a body has, when it rolls back to the factory version
COPY mindkit /opt/mindform/mindkit

ARG MINDFORM_VERSION=dev
LABEL org.opencontainers.image.title="mindform" org.opencontainers.image.version="${MINDFORM_VERSION}"
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    DISABLE_AUTOUPDATER=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
WORKDIR /mind
ENTRYPOINT ["/opt/mindform/entry.sh"]
