# Virtual ECU image — the executable Linux virtual image for the ECU.
# Build from the repository root:
#   docker build -f image/Dockerfile -t virtual-ecu:latest .
#
# Native on-target test apps (native_apps/, e.g. cpu_burnout) are
# compiled in a builder stage for the image architecture and copied
# into the runtime image at /opt/ecu/native_apps/ when
# INCLUDE_NATIVE_TEST_APPS=1 (default for this TEST platform image).
# A production image would build with INCLUDE_NATIVE_TEST_APPS=0 so
# no test payloads ship. TARGETARCH is set automatically by BuildKit
# (amd64/arm64); the preset mapping is amd64->linux-x86_64,
# arm64->linux-arm64.

# ---- builder: compile native test apps for the target arch --------
FROM --platform=$BUILDPLATFORM debian:bookworm-slim AS native-builder
ARG TARGETARCH
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        cmake make gcc libc6-dev python3 \
        $( [ "$TARGETARCH" = "arm64" ] && echo gcc-aarch64-linux-gnu libc6-dev-arm64-cross ) \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY native_apps/ ./native_apps/
RUN case "$TARGETARCH" in \
      amd64) PRESET=linux-x86_64 ;; \
      arm64) PRESET=linux-arm64 ;; \
      *) echo "unsupported TARGETARCH=$TARGETARCH" >&2; exit 1 ;; \
    esac \
    && cmake -S native_apps --preset "$PRESET" \
    && cmake --build "native_apps/build/$PRESET" \
    && cmake --install "native_apps/build/$PRESET" \
         --prefix "/opt/native-apps-dist" \
    && find /opt/native-apps-dist -type f

# ---- runtime: ECU software -----------------------------------------
FROM python:3.12-slim

LABEL org.opencontainers.image.title="Virtual ECU"
LABEL org.opencontainers.image.description="AUTOSAR Adaptive flavoured virtual ECU: execution/state/health managers, SOME/IP + SD, UDS diagnostics, DLT logging"

ARG INCLUDE_NATIVE_TEST_APPS=1
# SSH debugging access with the repository debug key (key-only,
# root). Test/debug image only: INCLUDE_SSH_DEBUG=0 for production.
ARG INCLUDE_SSH_DEBUG=1

ENV ECU_SSH_DEBUG=${INCLUDE_SSH_DEBUG} \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ECU_BIND_HOST=0.0.0.0 \
    ECU_ADVERTISED_HOST=172.28.0.10 \
    ECU_PERSISTENCY_PATH=/var/lib/virtual-ecu/persistency.json \
    ECU_NATIVE_APPS_DIR=/opt/ecu/native_apps

WORKDIR /opt/ecu

# ECU software is stdlib-only, so no pip install is needed.
COPY ecu/ ./ecu/
COPY image/ssh/ ./ssh/
COPY image/entrypoint.sh ./entrypoint.sh
RUN chmod +x ./entrypoint.sh \
    && if [ "$INCLUDE_SSH_DEBUG" = "1" ]; then \
         apt-get update \
         && apt-get install -y --no-install-recommends openssh-server \
         && rm -rf /var/lib/apt/lists/*; \
       fi

# Native test payloads (test image only; see header comment).
COPY --from=native-builder /opt/native-apps-dist/ /tmp/native-apps-dist/
RUN if [ "$INCLUDE_NATIVE_TEST_APPS" = "1" ]; then \
      mkdir -p /opt/ecu/native_apps \
      && cp -r /tmp/native-apps-dist/. /opt/ecu/native_apps/; \
    fi \
    && rm -rf /tmp/native-apps-dist

RUN useradd --system --home /opt/ecu ecu \
    && mkdir -p /var/lib/virtual-ecu /opt/ecu/native_apps \
    && chown -R ecu:ecu /opt/ecu /var/lib/virtual-ecu
# Entrypoint runs as root only to start sshd; ECU runs as ecu user.
USER root

VOLUME ["/var/lib/virtual-ecu"]

# 22/tcp SSH (key-only root debugging), 13400 tcp+udp DoIP
# diagnostics (ISO 13400-2:2019), 30501/udp SOME/IP,
# 30490/udp SOME/IP-SD, 30502/udp NM3 network management
EXPOSE 22/tcp 3490/tcp 13400/tcp 13400/udp 30501/udp 30490/udp 30502/udp

# Healthy when NM answers status (awake or asleep: a sleeping ECU
# is a valid state, diagnostics are intentionally down then).
HEALTHCHECK --interval=2s --timeout=2s --start-period=3s --retries=10 \
    CMD python3 -c "import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.settimeout(1); s.sendto(bytes.fromhex('4E4D3302'),('127.0.0.1',30502)); s.recvfrom(64)" || exit 1

ENTRYPOINT ["/opt/ecu/entrypoint.sh"]
