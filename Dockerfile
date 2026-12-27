# syntax=docker/dockerfile:1
# COPY can't fetch from git, and supervisord drops to each service's own user
# hadolint global ignore=DL3002,DL3020

ARG CTFD_VERSION=latest

# ./build can replace either of these stages with a local checkout
FROM scratch AS first-blood
ARG FIRST_BLOOD_REPO
ARG FIRST_BLOOD_COMMIT
ADD ${FIRST_BLOOD_REPO}#${FIRST_BLOOD_COMMIT} /

FROM scratch AS discord
ARG DISCORD_REPO
ARG DISCORD_COMMIT
ADD ${DISCORD_REPO}#${DISCORD_COMMIT} /

FROM ctfd/ctfd:${CTFD_VERSION}
USER 0
WORKDIR /opt/CTFd

# The files in /data belong to these IDs. They must never change, or an
# upgraded image can't read the data an older one wrote.
RUN groupadd --gid 1002 mysql \
    && useradd --no-log-init --uid 1002 --gid 1002 --home-dir /nonexistent --shell /usr/sbin/nologin mysql \
    && groupadd --gid 1003 redis \
    && useradd --no-log-init --uid 1003 --gid 1003 --home-dir /nonexistent --shell /usr/sbin/nologin redis

# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        mariadb-server \
        patch \
        redis-server \
        supervisor \
        tini \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* /var/lib/mysql /etc/mysql/debian.cnf

COPY --from=first-blood --chown=1001:1001 / CTFd/plugins/CTFd_first_blood/
COPY --from=discord --chown=1001:1001 / CTFd/plugins/ctfd-discord-webhook-plugin/
COPY patches /tmp/patches
RUN --mount=type=cache,target=/root/.cache/pip set -e; \
    for patch in /tmp/patches/*.patch; do \
        plugin="$(basename "${patch}" .patch)"; \
        patch --directory "CTFd/plugins/${plugin}" --strip 1 --fuzz 0 --no-backup-if-mismatch < "${patch}"; \
    done; \
    for requirements in CTFd/plugins/*/requirements.txt; do \
        pip install --retries 30 --timeout 10 -r "${requirements}"; \
    done; \
    rm -rf /tmp/patches

COPY --chown=1001:1001 plugins/ CTFd/plugins/
COPY --chown=1001:1001 themes/ CTFd/themes/
COPY rootfs/ /

ARG CTFD_VERSION
ARG IMAGE_VERSION=dev
RUN printf 'CTFD_VERSION=%s\nIMAGE_VERSION=%s\n' "${CTFD_VERSION}" "${IMAGE_VERSION}" > /etc/scoreboard/version

LABEL org.opencontainers.image.title="RFCTF scoreboard" \
      org.opencontainers.image.version="${IMAGE_VERSION}" \
      org.opencontainers.image.source="https://github.com/rfhs/rfctf-scoreboard"

VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=5m --start-interval=2s CMD ["scoreboard-healthcheck"]
ENTRYPOINT ["tini", "--", "scoreboard-entrypoint"]
