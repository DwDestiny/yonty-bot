FROM python:3.12-slim AS base

# System tools: git for tasks/worktrees, ca-certificates for HTTPS,
# bubblewrap/tzdata for the Linux sandbox and instance timezone support.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates bubblewrap tzdata \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# Run as a non-root user; instance state and credentials stay outside the image.
RUN useradd --create-home --shell /bin/bash --uid 10001 yonty
WORKDIR /app
COPY --chown=yonty:yonty . /app

# Node.js 20 LTS is used by the Feishu/WeCom shared gateway.
FROM node:20-slim AS node20

FROM base
COPY --from=node20 /usr/local/bin/node /usr/local/bin/node
COPY --from=node20 /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

USER yonty
ENV PYTHONUNBUFFERED=1

# Safe default: run the bundled demo without network access or instance credentials.
CMD ["python3", "/app/scripts/cli.py", "demo", "--auto"]

# Production usage: generate an instance on the host (python3 scripts/setup.py), then mount it
# into the container and run bridge.py from that mounted instance:
#   docker run --rm -v /path/to/instance:/data/instance -w /data/instance \
#     yonty-bot:local python3 /data/instance/bridge.py
