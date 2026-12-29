#!/usr/bin/env sh
# Roda a suíte inteira no Termux oficial (imagem termux/termux-docker), sem celular.
#
#   sh scripts/testar-termux.sh        # testa o último commit desta cópia
#
# Pega o que o Linux comum esconde: sem /tmp, sem /bin/sh, Python e OpenSSH do Termux.
# NÃO substitui o aparelho: não há Android, bateria, boot, nem encerramento por economia de energia.
# Precisa do docker e de internet (imagem e pacotes do Termux). O contêiner é apagado no fim.
# RYX_CA_BUNDLE=<arquivo>: certificados extras, para redes com proxy que inspeciona HTTPS.
# Saída 0 = tudo passou; 1 = alguma suíte falhou; 2 = não deu para montar o ambiente.
set -eu

IMAGEM=${RYX_TERMUX_IMAGEM:-termux/termux-docker:x86_64}
SUITES="unit security integration installer compatibility"
REPO=$(cd "$(dirname "$0")/.." && pwd)
die() { printf 'erro: %s\n' "$*" >&2; exit 2; }

command -v docker >/dev/null 2>&1 || die "docker não encontrado"
docker info >/dev/null 2>&1 || die "o docker não está rodando"
[ -z "$(git -C "$REPO" status --porcelain --untracked-files=no)" ] ||
  printf 'aviso: há mudanças sem commit; elas NÃO entram no teste\n' >&2

PASTA=$(mktemp -d)
CAIXA=
# shellcheck disable=SC2329  # chamada pelo trap
limpar() {
  [ -z "$CAIXA" ] || docker rm -f "$CAIXA" >/dev/null 2>&1 || true
  rm -rf -- "$PASTA"
}
trap limpar EXIT
trap 'exit 130' HUP INT TERM

printf 'commit: %s\nimagem: %s\n' "$(git -C "$REPO" rev-parse HEAD)" "$IMAGEM"
git -C "$REPO" bundle create -q "$PASTA/ryx.bundle" HEAD
: >"$PASTA/ca.crt"
[ -z "${RYX_CA_BUNDLE:-}" ] || cat -- "$RYX_CA_BUNDLE" >"$PASTA/ca.crt"

cat >"$PASTA/preparar.sh" <<'FIM'
set -eu
export LD_PRELOAD="$PREFIX/lib/libtermux-exec.so"
cd "$HOME"
if [ -s "$PREFIX/tmp/ryx-ca.crt" ]; then
  printf 'Acquire::https::CAInfo "%s";\n' "$PREFIX/tmp/ryx-ca.crt" >"$PREFIX/etc/apt/apt.conf.d/99ryx"
  export PIP_CERT="$PREFIX/tmp/ryx-ca.crt"
fi
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get -y -o Dpkg::Options::=--force-confnew full-upgrade
apt-get -y install python git openssh curl zsh termux-services
python -m pip install --quiet setuptools
git clone -q "$PREFIX/tmp/ryx.bundle" ryx
FIM
cat >"$PASTA/suite.sh" <<'FIM'
export LD_PRELOAD="$PREFIX/lib/libtermux-exec.so"
# Login no formato do Termux: "system", o da imagem, é palavra comum e acusaria nome pessoal nos arquivos.
LOGNAME="u0_a$(id -u)"
export LOGNAME
[ ! -s "$PREFIX/tmp/ryx-ca.crt" ] || export PIP_CERT="$PREFIX/tmp/ryx-ca.crt"
cd "$HOME/ryx"
[ "$1" != servidor ] || exec python scripts/testar-servidor.py
exec python -m unittest discover -v -s "tests/$1" -t .
FIM

# O nome sem valor repassa o proxy do ambiente sem escrevê-lo na linha de comando.
CAIXA=$(docker run -d --network host -e HTTPS_PROXY -e https_proxy "$IMAGEM" sleep 3600) ||
  die "não consegui abrir o contêiner"
TMP_T=/data/data/com.termux/files/usr/tmp
docker cp -q "$PASTA/ryx.bundle" "$CAIXA:$TMP_T/ryx.bundle"
docker cp -q "$PASTA/ca.crt" "$CAIXA:$TMP_T/ryx-ca.crt"
docker cp -q "$PASTA/preparar.sh" "$CAIXA:$TMP_T/preparar.sh"
docker cp -q "$PASTA/suite.sh" "$CAIXA:$TMP_T/suite.sh"
docker exec "$CAIXA" sh -c "chmod 644 $TMP_T/ryx.bundle $TMP_T/ryx-ca.crt $TMP_T/*.sh"

printf 'instalando python, git, openssh e termux-services do Termux...\n'
docker exec -u system "$CAIXA" sh "$TMP_T/preparar.sh" >"$PASTA/preparar.log" 2>&1 || {
  tail -20 "$PASTA/preparar.log" >&2
  die "a preparação falhou"
}
docker exec -u system "$CAIXA" python --version

# Cada suíte num processo do host: em segundo plano dentro do sh, o Ctrl+C dos testes seria ignorado.
for s in $SUITES; do
  (
    if docker exec -u system "$CAIXA" sh "$TMP_T/suite.sh" "$s" >"$PASTA/$s.log" 2>&1; then
      echo PASS >"$PASTA/$s.fim"
    else
      echo FAIL >"$PASTA/$s.fim"
    fi
  ) &
done
wait

status=0
for s in $SUITES; do
  fim=$(cat "$PASTA/$s.fim")
  # Suíte que não rodou teste nenhum não é PASS.
  grep -q '^Ran [1-9]' "$PASTA/$s.log" || fim=FAIL
  printf '%s %s: %s\n' "$fim" "$s" "$(grep -E '^(Ran|OK|FAILED)' "$PASTA/$s.log" | tr '\n' ' ')"
  grep -E "\.\.\. skipped" "$PASTA/$s.log" | sed 's/^/  pulado: /' || true
  [ "$fim" != PASS ] || continue
  status=1
  if grep -q '^=====' "$PASTA/$s.log"; then sed -n '/^=====/,$p' "$PASTA/$s.log"; else tail -20 "$PASTA/$s.log"; fi
done

# Depois das suítes: mede tempo de supervisor, e a máquina cheia atrapalharia.
docker exec -u system "$CAIXA" sh "$TMP_T/suite.sh" servidor || status=1
exit "$status"
