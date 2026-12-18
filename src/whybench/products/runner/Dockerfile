# The isolated runner for agent product runs: the four CLIs, Python for sql.py, nothing else.
# No whybench, no tasks, no truth. Built by `whybench products setup`.
FROM node:22-bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*
ARG CLAUDE_CODE=latest
ARG CODEX=latest
ARG GEMINI_CLI=latest
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE} @openai/codex@${CODEX} \
        @google/gemini-cli@${GEMINI_CLI} \
 && npm cache clean --force
# Antigravity CLI: Google's installer checks the download's sha512 before installing.
RUN curl -fsSL https://antigravity.google/cli/install.sh -o /tmp/agy-install.sh \
 && HOME=/tmp/agy-home bash /tmp/agy-install.sh --dir /usr/local/bin \
 && rm -rf /tmp/agy-install.sh /tmp/agy-home && agy --version
RUN mkdir -p /home/runner /task && chmod 777 /home/runner /task
ENV HOME=/home/runner NO_BROWSER=true
WORKDIR /task
USER node
