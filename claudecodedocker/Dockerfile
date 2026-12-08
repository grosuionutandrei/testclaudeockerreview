# Claude Code in a container, with Python 3.11 for running project code.
# node:22-bookworm-slim = Debian 12, whose python3 is 3.11.
FROM node:22-bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      git ca-certificates curl less ripgrep \
      python3 python3-venv python3-pip \
 && rm -rf /var/lib/apt/lists/*

# Install Claude Code globally.
RUN npm install -g @anthropic-ai/claude-code \
 && npm cache clean --force

# Keep ALL Claude config + login under one folder, which is a named volume.
# (Without this, Claude also writes ~/.claude.json outside that folder.)
ENV CLAUDE_CONFIG_DIR=/home/node/.claude

# Create the mount points owned by the non-root "node" user, so the named
# volume inherits that ownership the first time it is created.
RUN mkdir -p /home/node/.claude /workspace \
 && chown -R node:node /home/node/.claude /workspace

USER node
WORKDIR /workspace

CMD ["claude"]
