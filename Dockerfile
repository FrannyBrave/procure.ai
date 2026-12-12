# syntax=docker/dockerfile:1

FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

COPY requirements.txt .
RUN python -m pip install --upgrade pip && \
    pip wheel --wheel-dir /wheels -r requirements.txt


FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_SERVER_HEADLESS=true \
    PROCUREAI_PUBLIC_DEMO=1 \
    AGENT_DISABLE_LIVE=1

WORKDIR /app

RUN groupadd --system procureai && \
    useradd --system --gid procureai --create-home procureai

COPY --from=builder /wheels /wheels
RUN python -m pip install --no-cache-dir --no-index --find-links=/wheels /wheels/* && \
    rm -rf /wheels

COPY --chown=procureai:procureai app.py mcp_server.py pyproject.toml ./
COPY --chown=procureai:procureai .streamlit ./.streamlit
COPY --chown=procureai:procureai agent ./agent
COPY --chown=procureai:procureai services ./services
COPY --chown=procureai:procureai data ./data
COPY --chown=procureai:procureai benchmarks ./benchmarks
COPY --chown=procureai:procureai results ./results
COPY --chown=procureai:procureai evals ./evals

RUN mkdir -p /app/state /app/runs && chown -R procureai:procureai /app/state /app/runs

USER procureai

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3)" || exit 1

CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0"]
