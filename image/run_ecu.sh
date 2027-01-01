#!/usr/bin/env bash
# Start the virtual ECU.
#
#   ./image/run_ecu.sh            # Docker image on 172.28.0.10 (default)
#   ./image/run_ecu.sh --local    # no Docker: run ECU software directly
#   ./image/run_ecu.sh --down     # stop the Docker ECU
set -euo pipefail
cd "$(dirname "$0")/.."

case "${1:-docker}" in
  docker)
    docker compose -f image/docker-compose.yml up --build -d
    echo "ECU starting at 172.28.0.10 (diag tcp/13400, SOME/IP udp/30501, SD udp/30490)"
    echo "Logs: docker compose -f image/docker-compose.yml logs -f ecu"
    ;;
  --local)
    echo "Running ECU software directly (Ctrl-C to stop)."
    echo "Ports: diag tcp/${ECU_DIAG_PORT:-13400}, SOME/IP udp/${ECU_SOMEIP_PORT:-30501}, SD udp/${ECU_SD_PORT:-30490}"
    ECU_BIND_HOST="${ECU_BIND_HOST:-0.0.0.0}" \
    ECU_ADVERTISED_HOST="${ECU_ADVERTISED_HOST:-127.0.0.1}" \
      exec python3 -m ecu.main
    ;;
  --down)
    docker compose -f image/docker-compose.yml down
    ;;
  *)
    echo "usage: $0 [docker|--local|--down]" >&2
    exit 2
    ;;
esac
