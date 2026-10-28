# The minds' computer: a small Debian userland with Python, run without network
# and without privileges (see packages/mind/src/mindform/env/computer.py for the run flags).
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends bash coreutils procps less nano bc jq file tree \
 && rm -rf /var/lib/apt/lists/* \
 && useradd -m -u 1000 -s /bin/bash mind
USER mind
WORKDIR /workspace
ENV HOME=/home/mind PYTHONDONTWRITEBYTECODE=1
CMD ["sleep", "infinity"]
