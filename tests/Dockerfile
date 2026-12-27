# syntax=docker/dockerfile:1
# The scoreboard image plus what its tests need. Never published.
ARG IMAGE=rfctf-scoreboard:latest
ARG CTFD_VERSION=latest

# Apart from the scoreboard, so that rebuilding it doesn't download these again
FROM ctfd/ctfd:${CTFD_VERSION} AS packages
USER 0
RUN --mount=type=cache,target=/root/.cache/pip \
    pip wheel --retries 30 --timeout 10 --wheel-dir /wheels pytest==8.4.2 pytest-xdist==3.8.0 \
    && python -m venv /opt/moto \
    && /opt/moto/bin/pip install --retries 30 --timeout 10 'moto[server,sqs]==5.1.20'

FROM ${IMAGE}
COPY --from=packages /opt/moto /opt/moto
RUN --mount=from=packages,source=/wheels,target=/wheels pip install --no-cache-dir --no-index /wheels/*.whl
