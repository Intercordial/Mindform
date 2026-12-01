# The Mindform relay: system/relay/relay.py and the body's nostr.py, on the same Python and websockets as the
# Mindform image. Build from the repository's root: docker build -f system/relay/Dockerfile -t mindform-relay .
FROM debian:bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-websockets \
 && rm -rf /var/lib/apt/lists/*
COPY system/relay/relay.py body/lib/nostr.py /opt/relay/
RUN useradd -r -u 7447 relay && mkdir /data && chown relay /data
USER relay
VOLUME /data
EXPOSE 7447
ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["python3", "/opt/relay/relay.py", "--listen", "0.0.0.0:7447", "--db", "/data/relay.db", "--policy", "/data/policy.json"]
