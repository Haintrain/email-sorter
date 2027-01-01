# The app for a server or cloud host. See docs/HOSTING.md.
#   docker build -t email-sorter .                          for any AI with an API key, or Ollama
#   docker build -t email-sorter --target claude-code .     adds the Claude Code command line, to use a Claude plan
FROM node:22-slim AS claude-download
RUN npm install --global @anthropic-ai/claude-code && cp -L "$(command -v claude)" /claude

FROM python:3.13-slim AS app
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir ".[api]" \
    && useradd --create-home --uid 1000 sorter \
    && install -d -o sorter -g sorter /data
ENV EMAIL_SORTER_HOME=/data PYTHONUNBUFFERED=1
VOLUME /data
USER sorter
ENTRYPOINT ["email-sorter"]
CMD ["watch"]

FROM app AS claude-code
COPY --from=claude-download /claude /usr/local/bin/claude

# The last stage is what gets built when no target is named.
FROM app
