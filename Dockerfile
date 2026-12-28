FROM python:3.13-slim-bookworm AS build

WORKDIR /app

ENV POETRY_VIRTUALENVS_IN_PROJECT=true

RUN pip install --no-cache-dir poetry==2.5.3

COPY pyproject.toml poetry.lock README.md ./
RUN poetry install --only main --no-root --no-interaction

COPY synapse_mcp ./synapse_mcp
RUN poetry build --format wheel \
    && .venv/bin/python -m ensurepip \
    && .venv/bin/python -m pip install --no-cache-dir --no-deps dist/*.whl \
    && .venv/bin/python -m pip uninstall --yes pip

FROM python:3.13-slim-bookworm

RUN useradd --create-home --uid 10001 synapse \
    && install --directory --owner synapse --group synapse --mode 0700 /data

COPY --from=build /app/.venv /app/.venv

ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 SYNAPSE_MCP_STATE=/data

USER synapse
EXPOSE 8765

ENTRYPOINT ["synapse-mcp"]
CMD ["--transport", "oauth", "--host", "0.0.0.0"]
