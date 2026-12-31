#!/usr/bin/env sh
# Roda no aparelho (Termux) as checagens A15-6, A15-7 e A15-11 de docs/reference/COMPATIBILITY.md.
#
#   sh scripts/verificar-a15.sh antes    # suíte, doctor, automation e enfileira uma tarefa
#   (feche o Termux de verdade: notificação → Exit; abra de novo)
#   sh scripts/verificar-a15.sh depois   # roda a fila e confere o SHA-256
#
# Usa o código desta pasta (PYTHONPATH=src), sem instalar nada, e grava só em
# $RYX_HOME (padrão: ~/ryx-verificacao), separado da config de verdade.
# Cada fase grava o relatório em $RYX_HOME/relatorio-<fase>.txt.
# Saída 0 = tudo PASS; 1 = alguma checagem FAIL; 2 = uso errado.
# RYX_VERIFICAR_SEM_SUITE=1 pula a suíte (usado pelos próprios testes).
set -eu

fase=${1:-}
case "$fase" in
  antes | depois) ;;
  *)
    printf 'uso: sh scripts/verificar-a15.sh antes|depois\n' >&2
    exit 2
    ;;
esac

REPO=$(cd "$(dirname "$0")/.." && pwd)
PYTHON=${PYTHON:-python3}
RYX_HOME=${RYX_HOME:-$HOME/ryx-verificacao}
PYTHONPATH="$REPO/src"
export RYX_HOME PYTHONPATH
mkdir -p "$RYX_HOME/config"
RELATORIO="$RYX_HOME/relatorio-$fase.txt"
: >"$RELATORIO"
status=0

say() { printf '%s\n' "$*" | tee -a "$RELATORIO"; }
resultado() { say "RESULTADO $1: $2"; [ "$2" = PASS ] || status=1; }
ryx() { "$PYTHON" -P -m ryx "$@" 2>&1 | tee -a "$RELATORIO"; }

say "== fase: $fase"
say "data (UTC): $(date -u '+%Y-%m-%dT%H:%M:%SZ')"
say "commit: $(git -C "$REPO" rev-parse HEAD 2>/dev/null || echo desconhecido)"
say "máquina: $(uname -srm)"
say "python: $("$PYTHON" -c 'import sys; print(sys.version.split()[0])')"

if [ "$fase" = antes ]; then
  if [ "${RYX_VERIFICAR_SEM_SUITE:-}" = 1 ]; then
    say "suíte: pulada (RYX_VERIFICAR_SEM_SUITE=1)"
  else
    say "== suíte"
    if (cd "$REPO" && "$PYTHON" -m unittest discover -s tests -t . >"$RYX_HOME/suite.log" 2>&1); then
      tail -3 "$RYX_HOME/suite.log" | tee -a "$RELATORIO"
      resultado suite PASS
    else
      tail -30 "$RYX_HOME/suite.log" | tee -a "$RELATORIO"
      resultado suite FAIL
    fi
  fi

  say "== A15-6: doctor e automation"
  ryx doctor | tail -3 || true
  campos=$("$PYTHON" -P -m ryx doctor --json 2>/dev/null | "$PYTHON" -c '
import json, sys
d = json.load(sys.stdin)
print(d.get("node_state", ""), d.get("severity", ""))
' || true)
  say "doctor --json: node_state/severity = ${campos:-ausentes}"
  ryx automation list || true
  if [ -n "$(printf '%s' "$campos" | tr -d ' ')" ] && grep -q 'orçamento:' "$RELATORIO"; then
    resultado A15-6 PASS
  else
    resultado A15-6 FAIL
  fi

  say "== A15-11: diagnóstico do Android"
  "$PYTHON" -P -m ryx info 2>&1 | grep -E 'android|termux' | tee -a "$RELATORIO" || true
  if grep -q '] *processos: ' "$RELATORIO"; then
    if grep -q '] *processos: .*não medida' "$RELATORIO"; then
      resultado A15-11 FAIL
    else
      resultado A15-11 PASS
    fi
  else
    say "A15-11: NOT RUN (fora do Termux, ou Android anterior ao 12)"
  fi

  say "== A15-7: enfileirar"
  printf 'amostra ryx %s\n' "$(date -u '+%s')" >"$RYX_HOME/config/amostra.txt"
  saida=$("$PYTHON" -P -m ryx tasks submit checksum amostra.txt --apply 2>&1 || true)
  say "$saida"
  id=$(printf '%s\n' "$saida" | sed -n 's/^tarefa \([0-9a-f]*\) enfileirada.*/\1/p')
  if [ -n "$id" ]; then
    printf '%s\n' "$id" >"$RYX_HOME/tarefa-id"
    ryx tasks list || true
    say "AGORA: feche o Termux de verdade (notificação → Exit), abra de novo e rode:"
    say "  sh scripts/verificar-a15.sh depois"
  else
    resultado A15-7-enfileirar FAIL
  fi
else
  if [ ! -s "$RYX_HOME/tarefa-id" ]; then
    say "nenhuma tarefa enfileirada: rode a fase 'antes' primeiro"
    exit 1
  fi
  id=$(cat "$RYX_HOME/tarefa-id")
  say "== A15-7: rodar a fila depois do reinício (tarefa $id)"
  ryx tasks run --apply || true
  ryx tasks show "$id" || true
  esperado=$("$PYTHON" -c '
import hashlib, sys
print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())
' "$RYX_HOME/config/amostra.txt" 2>/dev/null) || esperado="(amostra.txt sumiu)"
  say "sha256 esperado: $esperado"
  if grep -q "^estado: SUCCEEDED" "$RELATORIO" && grep -q "^sha256: $esperado" "$RELATORIO"; then
    resultado A15-7 PASS
  else
    resultado A15-7 FAIL
  fi
fi

say "relatório: $RELATORIO"
exit "$status"
