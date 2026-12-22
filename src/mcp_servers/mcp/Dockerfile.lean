FROM python:3.12-slim-bookworm
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates elan git ripgrep \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir lean-lsp-mcp==0.31.0 \
    && useradd -m -u 10001 mcp \
    && mkdir -p /workspace \
    && chown mcp:mcp /workspace
COPY --chmod=755 start-lean.sh /usr/local/bin/start-lean
COPY lean_scratch_mcp_server.py /usr/local/lib/lean_scratch_mcp_server.py
USER mcp
WORKDIR /workspace
ENTRYPOINT ["/usr/local/bin/start-lean"]
