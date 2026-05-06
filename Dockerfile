# syntax=docker/dockerfile:1

FROM python:3.12-slim AS build
WORKDIR /src
RUN pip install --no-cache-dir build
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY maps ./maps
RUN python -m build --wheel --outdir /dist

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CARTWRIGHT_SERVER__HOST=0.0.0.0 \
    CARTWRIGHT_SERVER__PORT=8000 \
    CARTWRIGHT_SERVER__MAP=demo-dc \
    CARTWRIGHT_STORE__PATH=/data/cartwright.db
RUN useradd --system --uid 10001 --no-create-home --home-dir /nonexistent cartwright \
    && mkdir /data \
    && chown cartwright /data
COPY --from=build /dist/*.whl /tmp/
RUN pip install /tmp/*.whl && rm /tmp/*.whl
USER cartwright
WORKDIR /data
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"
ENTRYPOINT ["cartwright"]
CMD ["serve"]
