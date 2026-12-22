#!/usr/bin/env bash
# Talos Test Runner - Unified test management script
#
# Usage: ./scripts/run_tests.sh [command] [options]
#
# Commands:
#   unit        - Fast tests, no services needed
#   integration - Requires Neo4j + Milvus (starts services)
#   e2e         - Uses integration stack (Talos has no dedicated e2e suite yet)
#   all         - Run all tests
#
# Service commands:
#   up          - Start integration services
#   down        - Stop integration services
#   status      - Show service status
#   logs        - Show service logs

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

cd "${REPO_ROOT}"

COMPOSE_FILE="${COMPOSE_FILE:-${REPO_ROOT}/containers/docker-compose.test.yml}"
export COMPOSE_FILE

start_services() {
  RUN_TESTS=0 KEEP_STACK_RUNNING=1 "${SCRIPT_DIR}/run_integration_stack.sh"
}

stop_services() {
  docker compose -f "${COMPOSE_FILE}" down
}

show_status() {
  docker compose -f "${COMPOSE_FILE}" ps
}

show_logs() {
  docker compose -f "${COMPOSE_FILE}" logs --tail=200
}

run_unit() {
  poetry run pytest tests/ -m "not integration" -v "$@"
}

run_integration() {
  KEEP_STACK_RUNNING=1 "${SCRIPT_DIR}/run_integration_stack.sh" tests/integration/ -v "$@"
}

run_e2e() {
  echo -e "${YELLOW}Talos has no dedicated e2e suite yet; running integration tests.${NC}"
  run_integration "$@"
}

run_all() {
  KEEP_STACK_RUNNING=1 "${SCRIPT_DIR}/run_integration_stack.sh" tests/ -v "$@"
}

case "${1:-help}" in
  unit|u)
    shift
    run_unit "$@"
    ;;
  integration|int|i)
    shift
    run_integration "$@"
    ;;
  e2e|end-to-end)
    shift
    run_e2e "$@"
    ;;
  all|a)
    shift
    run_all "$@"
    ;;
  up|start)
    start_services
    ;;
  down|stop)
    stop_services
    ;;
  status|st)
    show_status
    ;;
  logs|log)
    show_logs
    ;;
  help|--help|-h)
    echo -e "${CYAN}Talos Test Runner${NC}"
    echo "Usage: $0 <command> [pytest options]"
    ;;
  *)
    echo -e "${RED}Unknown command: $1${NC}"
    exit 1
    ;;
esac
