#!/usr/bin/env sh
# Teste completo dentro do Termux do próprio aparelho, sem computador. O mesmo comando, duas vezes:
#
#   sh scripts/testar-no-aparelho.sh   # 1ª vez: suíte, diagnóstico, fila e instalação de teste
#   (feche o Termux de verdade: notificação → Exit; abra de novo)
#   sh scripts/testar-no-aparelho.sh   # 2ª vez: a fila depois do reinício e o resumo
#
# Roda com prioridade mínima e nem começa com bateria abaixo de 30% ou aparelho a 42 °C ou mais
# (só mede com o Termux:API). A instalação usa HOME, RYX_HOME e venv temporários, apagados no fim:
# o ~/.bashrc e a config de verdade não entram. O teste do servidor usa um supervisor só dele: seus
# serviços e o sshd não são tocados; sem o termux-services, ele fica NOT RUN.
# Grava só em $RYX_HOME (padrão: ~/ryx-verificacao).
# Saída 0 = nada falhou; 1 = alguma checagem FAIL; 3 = não começou (bateria, calor ou Termux aberto).
# RYX_VERIFICAR_SEM_SUITE=1 pula a suíte e a instalação (usado pelos próprios testes).
# shellcheck disable=SC2030,SC2031  # instalar() troca HOME, RYX_HOME e PYTHON só dentro do subshell
set -eu

REPO=$(cd "$(dirname "$0")/.." && pwd)
PYTHON=${PYTHON:-python3}
RYX_HOME=${RYX_HOME:-$HOME/ryx-verificacao}
export PYTHON RYX_HOME
mkdir -p "$RYX_HOME"
MARCA="$RYX_HOME/falta-depois"
INSTALACAO="$RYX_HOME/relatorio-instalacao.txt"
SERVIDOR="$RYX_HOME/relatorio-servidor.txt"

resumo() {
  printf '\n===== RESUMO (mande esta parte) =====\ncommit: %s\n' "$(git -C "$REPO" rev-parse HEAD 2>/dev/null || echo desconhecido)"
  for f in "$RYX_HOME/relatorio-antes.txt" "$INSTALACAO" "$SERVIDOR" "$RYX_HOME/relatorio-depois.txt"; do
    [ ! -f "$f" ] || grep -E 'RESULTADO|NOT RUN|^(FAIL|ERROR):|^Ran |processos: ' "$f" || true
  done
}

# O python do Termux vem sem o pip embutido no ensurepip (é o pacote python-pip): copia o do sistema, sem rede.
# shellcheck disable=SC2329,SC2317  # quem chama é o `passo venv`, mais abaixo
criar_venv() {
  if "$PYTHON" -c 'import ensurepip, pathlib, sys
sys.exit(not any(pathlib.Path(ensurepip.__file__).parent.glob("_bundled/pip-*.whl")))'; then
    "$PYTHON" -m venv "$1"
    return
  fi
  "$PYTHON" -m venv --without-pip "$1" || return 1
  origem=$("$PYTHON" -c 'import pathlib, pip; print(pathlib.Path(pip.__file__).parent)') || return 1
  destino=$("$1/bin/python" -c 'import sysconfig; print(sysconfig.get_path("purelib"))') || return 1
  cp -R "$origem" "$destino/pip"
}

instalar() (
  T=$(mktemp -d "$RYX_HOME/instalacao.XXXXXX") || exit 1
  trap 'rm -rf -- "$T"' EXIT
  trap 'exit 130' HUP INT TERM
  passo() {
    echo "-- $1"
    shift
    "$@" </dev/null 2>&1 || { echo "RESULTADO A15-13: FAIL"; exit 1; }
  }
  echo "== A15-13: instalar, reinstalar e remover a partir do pacote (venv temporário)"
  cd "$REPO" || exit 1
  passo venv criar_venv "$T/venv"
  passo pacote "$PYTHON" scripts/build-release.py --ref HEAD --out "$T/pacote"
  passo extrair tar -xzf "$T"/pacote/*.tar.gz -C "$T"
  unset PYTHONPATH
  export HOME="$T/home" RYX_HOME="$T/ryx" PYTHON="$T/venv/bin/python"
  mkdir "$HOME"
  cd "$T"/ryx-termux-toolkit-*/ || exit 1
  passo instalar sh install.sh --yes
  passo conferir sh scripts/verify-install.sh
  passo reinstalar sh install.sh --yes
  passo conferir sh scripts/verify-install.sh
  passo remover sh uninstall.sh --purge --yes
  if (cd / && "$PYTHON" -c 'import ryx') 2>/dev/null; then
    echo "o pacote continua instalado"
    echo "RESULTADO A15-13: FAIL"
    exit 1
  fi
  echo "RESULTADO A15-13: PASS"
)

if [ -f "$MARCA" ]; then
  if [ "$(cat "$MARCA")" = "$PPID" ]; then
    printf 'O Termux ainda é o mesmo. Feche de verdade (notificação → Exit), abra e rode de novo.\n' >&2
    exit 3
  fi
  status=0
  sh "$REPO/scripts/verificar-a15.sh" depois || status=1
  rm -f -- "$MARCA"
  resumo
  if grep -q 'RESULTADO.*FAIL' "$RYX_HOME/relatorio-antes.txt" "$INSTALACAO" "$SERVIDOR" 2>/dev/null; then status=1; fi
  exit "$status"
fi

if command -v termux-battery-status >/dev/null 2>&1; then
  # O prazo é porque o termux-battery-status trava quando falta o app Termux:API.
  if ! "$PYTHON" -c '
import json, subprocess, sys, tempfile
try:
    # Arquivo, não pipe: um filho que sobre depois do prazo não segura a leitura.
    with tempfile.TemporaryFile() as saida:
        cmd = ["termux-battery-status"]
        subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=saida, stderr=subprocess.DEVNULL, timeout=10)
        saida.seek(0)
        d = json.loads(saida.read())
    carga, calor = float(d["percentage"]), float(d["temperature"])
except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
    print("bateria: não medida")
    sys.exit(0)
print(f"bateria: {carga:.0f}%, {calor:.0f} °C")
sys.exit(carga < 30 or calor >= 42)
'; then
    printf 'Não comecei: carregue até 30%% ou deixe o aparelho esfriar, e rode de novo.\n' >&2
    exit 3
  fi
else
  printf 'bateria: não medida (sem o Termux:API)\n'
fi

rm -f -- "$INSTALACAO" "$SERVIDOR" "$RYX_HOME/relatorio-depois.txt"
printf 'Pode levar vários minutos parado na suíte. Deixe o Termux aberto na tela.\n'
status=0
nice -n 19 sh "$REPO/scripts/verificar-a15.sh" antes || status=1
if [ "${RYX_VERIFICAR_SEM_SUITE:-}" = 1 ]; then
  echo "A15-13: NOT RUN (RYX_VERIFICAR_SEM_SUITE=1)" >"$INSTALACAO"
  echo "A15-15: NOT RUN (RYX_VERIFICAR_SEM_SUITE=1)" >"$SERVIDOR"
else
  instalar >"$INSTALACAO" 2>&1 || status=1
  grep -q RESULTADO "$INSTALACAO" || echo "RESULTADO A15-13: FAIL (parou no meio)" >>"$INSTALACAO"
  [ "$status" = 0 ] || tail -15 "$INSTALACAO"
  servidor=0
  "$PYTHON" "$REPO/scripts/testar-servidor.py" >"$SERVIDOR" 2>&1 || servidor=$?
  case "$servidor" in
    0 | 3) ;; # 3 = falta o termux-services: fica NOT RUN no resumo, não é falha
    *) status=1; tail -15 "$SERVIDOR" ;;
  esac
  grep -q RESULTADO "$SERVIDOR" || echo "RESULTADO A15-15: FAIL (parou no meio)" >>"$SERVIDOR"
fi
resumo
printf '%s\n' "$PPID" >"$MARCA"
printf '\nFALTA UM PASSO: feche o Termux de verdade (notificação → Exit), abra e rode:\n  sh %s/scripts/testar-no-aparelho.sh\n' "$REPO"
exit "$status"
