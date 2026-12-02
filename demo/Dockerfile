FROM ghcr.io/astral-sh/uv:0.13-python3.13-trixie-slim@sha256:00e2b362982a5ce19eb3a51453ed76af92ccaaedccc0236fae83b27d994ae0f3

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/venv PATH=/venv/bin:$PATH \
    GATEWAY_HOST=0.0.0.0 DJANGO_SETTINGS_MODULE=demo.settings

COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --group demo --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --group demo --no-editable
COPY demo ./demo
RUN SECRET_KEY=collectstatic-only python demo/manage.py collectstatic --noinput -v 0 --skip-checks

RUN useradd --system --uid 10001 --home-dir /app gateway \
    && mkdir -p /data && chown gateway:gateway /data && chmod 700 /data
USER gateway

EXPOSE 8080 8000
CMD ["gateway"]
