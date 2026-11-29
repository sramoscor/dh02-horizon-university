#!/usr/bin/env bash
# T-ENV-01 — arranque desde cero con datos semilla (borra volúmenes), humo contra los contenedores reales y
# registro de evidencia. Uso: make env-check   o   bash scripts/t_env_01.sh
# Requiere Docker Engine + Compose v2 y Git. Desde la Evaluación 4 no requiere GNU Make: ejecuta los mismos
# comandos de Compose que el Makefile, así también corre en Git Bash (Windows). Sin rutas locales.
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p evidence/raw
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
LOG="evidence/raw/t-env-01-${STAMP}.log"
RESULT=FAILED
COMPOSE=${COMPOSE:-docker compose}
SOURCE_COMMIT=$(git rev-parse HEAD 2>/dev/null || echo unknown)
SOURCE_DIRTY=$(test -z "$(git status --porcelain -- . ':!evidence' 2>/dev/null)" && echo false || echo true)
export SOURCE_COMMIT SOURCE_DIRTY
test -f .env || cp .env.example .env
{
  echo "== T-ENV-01 ${STAMP} · commit ${SOURCE_COMMIT} · cambios sin confirmar: ${SOURCE_DIRTY}"
  echo "== docker: $(docker --version) · $(${COMPOSE} version)"
  echo "== 1. make clean (borra contenedores y volúmenes)" && ${COMPOSE} --profile test down -v --remove-orphans &&
  echo "== 2. make up (build + migraciones + seed + health checks)" && time ${COMPOSE} up -d --build --wait &&
  echo "== 3. estado de los servicios" && ${COMPOSE} ps &&
  echo "== 4. seed idempotente" && ${COMPOSE} run --rm migrate python -m backend.bootstrap.cli seed &&
  echo "== 5. humo extremo a extremo" && ${COMPOSE} --profile test run --rm test python -m tests.smoke
} 2>&1 | tee "$LOG"
[ "${PIPESTATUS[0]}" -eq 0 ] && RESULT=PASSED
echo "== resultado del arranque desde cero: ${RESULT}" | tee -a "$LOG"
# make evidence
ENV_SMOKE_RESULT=$RESULT ENV_SMOKE_LOG=$LOG ${COMPOSE} --profile test run --rm -e SOURCE_COMMIT -e SOURCE_DIRTY \
  -e ENV_SMOKE_RESULT="$RESULT" -e ENV_SMOKE_LOG="$LOG" test python -m tests.evidence_runner
