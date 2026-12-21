#!/usr/bin/env bash
# Renta Radar with Docker alone: no uv or Python on this machine.
#   ./renta-radar.sh up [local]                  start the pages (local: also the local model)
#   ./renta-radar.sh charts [--demo] [--lang es]  export figures and reload the dashboards
#   ./renta-radar.sh pull-model | down
#   ./renta-radar.sh demo | ingest [--dry-run] | ask '...' | chat | doctor | ...   any CLI command
set -euo pipefail
cd "$(dirname "$0")"

# created here so they belong to you; Docker would create them owned by root
mkdir -p data/raw_pdfs outputs/charts

compose=(docker compose)
[ -f .env ] && compose+=(--env-file .env)
compose+=(-f docker/docker-compose.yml)

lang=$(cat outputs/charts/lang 2>/dev/null || echo en)
profile=$(cat outputs/charts/profile 2>/dev/null || echo default)
if [ "${1-}" = charts ]; then
  lang=en profile=default
  args=("${@:2}")
  for i in "${!args[@]}"; do
    case "${args[$i]}" in
      --demo) profile=demo ;;
      --lang) lang=${args[$((i + 1))]-en} ;;
      --lang=*) lang=${args[$i]#--lang=} ;;
    esac
  done
fi
suffix=""
[ "$lang" = es ] && suffix=-es
CHAT_UID=$(id -u) CHAT_GID=$(id -g)
export CHAT_UID CHAT_GID CHAT_LANG=$lang CHAT_PROFILE=$profile CHARTS_SUFFIX=$suffix

case "${1-}" in
  "" | help | -h | --help) sed -n '2,6s/^# \{0,1\}//p' "$0" ;;
  up)
    if [ "${2-}" = local ]; then
      "${compose[@]}" --profile local-llm up -d --build
    else
      "${compose[@]}" up -d --build qdrant grafana chat
    fi
    "${compose[@]}" run --rm app doctor --wait-qdrant 30 --quiet
    ;;
  down) "${compose[@]}" --profile local-llm down ;;
  pull-model) "${compose[@]}" --profile local-llm exec ollama ollama pull "${OLLAMA_MODEL:-qwen2.5:3b}" ;;
  charts)
    "${compose[@]}" run --rm app "$@"
    echo "$lang" > outputs/charts/lang
    echo "$profile" > outputs/charts/profile
    "${compose[@]}" up -d --build grafana chat
    "${compose[@]}" restart grafana chat
    echo "dashboards: http://127.0.0.1:3000"
    ;;
  *) "${compose[@]}" run --rm app "$@" ;;
esac
