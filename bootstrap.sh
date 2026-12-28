#!/usr/bin/env sh
# Baixa o ryx de um repositório git e roda o install.sh. Não há URL padrão: informe a sua.
#   RYX_REPO_URL=<url> RYX_COMMIT=<sha completo> [RYX_REF=main] sh bootstrap.sh [opções do install.sh]
# O commit baixado precisa ser exatamente RYX_COMMIT (senão aborta). Sem RYX_COMMIT o script recusa,
# a menos que você aceite o risco com RYX_INSECURE=1 (instala sem conferir o que foi baixado).
set -eu

say() { printf '%s\n' "$*"; }
die() { printf 'erro: %s\n' "$*" >&2; exit 1; }

[ -n "${RYX_REPO_URL:-}" ] || die "defina RYX_REPO_URL (ex.: RYX_REPO_URL=git@exemplo:ryx-termux-toolkit.git)"
if [ -z "${RYX_COMMIT:-}" ] && [ "${RYX_INSECURE:-}" != 1 ]; then
  die "defina RYX_COMMIT=<sha completo do commit> para conferir o que será instalado (ou, por sua conta e risco, RYX_INSECURE=1)"
fi
RYX_REF=${RYX_REF:-main}
command -v git >/dev/null 2>&1 || die "git não encontrado (no Termux: pkg install git)"

# Modelo explícito: no macOS, `mktemp -d` sem modelo ignora $TMPDIR (usa a pasta do usuário).
# No Android não existe /tmp: sem TMPDIR (cron, ssh, serviço), a pasta temporária do Termux é $PREFIX/tmp.
if [ -n "${TMPDIR:-}" ]; then TMP_BASE=$TMPDIR
elif [ -d "${PREFIX:-}/tmp" ]; then TMP_BASE=${PREFIX:-}/tmp
else TMP_BASE=/tmp; fi
WORK=$(mktemp -d "$TMP_BASE/ryx.XXXXXX")
# Ctrl-C, kill ou terminal fechado: sai com 130 (e o trap de EXIT limpa); só o trap de EXIT apaga a pasta.
trap 'rm -rf -- "$WORK"' EXIT
trap 'exit 130' HUP INT TERM

# Senha na URL não pode ir parar no log.
say "baixando $(printf '%s' "$RYX_REPO_URL" | sed 's#//[^/@]*@#//***@#') ($RYX_REF)"
git clone --quiet --depth 1 --branch "$RYX_REF" -- "$RYX_REPO_URL" "$WORK/ryx"

if [ -n "${RYX_COMMIT:-}" ]; then
  got=$(git -C "$WORK/ryx" rev-parse HEAD)
  [ "$got" = "$RYX_COMMIT" ] || die "commit baixado ($got) difere do esperado ($RYX_COMMIT)"
  say "commit conferido: $got"
else
  say "aviso: RYX_INSECURE=1 e RYX_COMMIT não definido; o commit baixado não foi conferido"
fi

sh "$WORK/ryx/install.sh" "$@"
case " $* " in
  *" --dry-run "* | *" --help "* | *" -h "*) ;;
  *) say "a cópia baixada era temporária e já some: para desfazer, use o uninstall.sh de um clone do mesmo repositório" ;;
esac
