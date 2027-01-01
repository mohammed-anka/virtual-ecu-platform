# Virtual ECU image — the executable Linux virtual image for the ECU.
# Build from the repository root:
#   docker build -f image/Dockerfile -t virtual-ecu:latest .
FROM python:3.12-slim

LABEL org.opencontainers.image.title="Virtual ECU"
LABEL org.opencontainers.image.description="AUTOSAR Adaptive flavoured virtual ECU: execution/state/health managers, SOME/IP + SD, UDS diagnostics, DLT logging"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ECU_BIND_HOST=0.0.0.0 \
    ECU_ADVERTISED_HOST=172.28.0.10 \
    ECU_PERSISTENCY_PATH=/var/lib/virtual-ecu/persistency.json

WORKDIR /opt/ecu

# ECU software is stdlib-only, so no pip install is needed.
COPY ecu/ ./ecu/

RUN useradd --system --home /opt/ecu ecu \
    && mkdir -p /var/lib/virtual-ecu \
    && chown -R ecu:ecu /opt/ecu /var/lib/virtual-ecu
USER ecu

VOLUME ["/var/lib/virtual-ecu"]

# 13400 tcp+udp DoIP diagnostics (ISO 13400-2:2019), 30501/udp SOME/IP,
# 30490/udp SOME/IP-SD
EXPOSE 13400/tcp 13400/udp 30501/udp 30490/udp

HEALTHCHECK --interval=2s --timeout=2s --start-period=3s --retries=10 \
    CMD python3 -c "import socket; s=socket.create_connection(('127.0.0.1',13400),1); s.close()" || exit 1

ENTRYPOINT ["python3", "-m", "ecu.main"]
