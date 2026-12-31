#!/usr/bin/env sh
# Instala o ryx para o usuário atual (sem root). Pode rodar de novo: o resultado é o mesmo.
#   sh install.sh [--dry-run] [--yes] [--no-pip] [--skip-doctor] [--strict]
# Mostra o plano e pergunta antes de mudar qualquer coisa. Sem terminal na entrada (CI, pipe) não há a quem
# perguntar: avisa e segue. --yes dispensa a pergunta no terminal.
# Variáveis: PYTHON (padrão python3), RYX_HOME (isola tudo numa pasta), RYX_PIP_ARGS.
# O python roda com -P (3.11+): a pasta atual não entra no sys.path, então um ryx/ plantado
# ali não vira o "ryx" importado; PYTHONPATH continua valendo (modo --no-pip com PYTHONPATH=src).
set -eu

REPO_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PYTHON=${PYTHON:-python3}
DRY_RUN=0
YES=0
USE_PIP=1
RUN_DOCTOR=1
STRICT=0

usage() {
  cat <<'EOF'
Uso: sh install.sh [opções]
  --dry-run       só mostra o plano (não grava nada, nem com --yes)
  --yes           não pergunta antes de aplicar o plano
  --no-pip        não instala o pacote; só copia templates/config e roda o doctor
                  (para desenvolvimento: use com PYTHONPATH=src)
  --skip-doctor   não roda o diagnóstico no fim
  --strict        sai com 1 se o diagnóstico (doctor) reportar FALHA
  -h, --help      esta ajuda
No terminal, mostra o plano e só segue com "s" ou "sim"; recusar sai com 1, sem mudar nada.
Sem terminal na entrada (CI, pipe), mostra o plano e segue sem perguntar.
EOF
}

say() { printf '%s\n' "$*"; }
die() { printf 'erro: %s\n' "$*" >&2; exit 1; }

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --yes) YES=1 ;;
    --no-pip) USE_PIP=0 ;;
    --skip-doctor) RUN_DOCTOR=0 ;;
    --strict) STRICT=1 ;;
    -h | --help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done

data_dir() {
  if [ -n "${RYX_HOME:-}" ]; then
    printf '%s\n' "$RYX_HOME/data"
  else
    printf '%s\n' "${XDG_DATA_HOME:-$HOME/.local/share}/ryx"
  fi
}

in_termux() {
  [ -z "${TERMUX_VERSION:-}" ] || return 0
  case "${PREFIX:-}" in *com.termux*) return 0 ;; esac
  return 1
}

in_venv() {
  "$PYTHON" -P -c 'import sys; sys.exit(0 if sys.prefix != sys.base_prefix else 1)'
}

command -v "$PYTHON" >/dev/null 2>&1 || die "$PYTHON não encontrado (no Termux: pkg install python)"
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' ||
  die "é preciso Python 3.11 ou mais novo"

[ -f "$REPO_DIR/pyproject.toml" ] || die "rode o install.sh de dentro do repositório do ryx"

DATA=$(data_dir)
say "ryx: instalando a partir de $REPO_DIR"

# Cópia de templates/ e config/ com manifesto (v2.1 §21): SHA-256 de cada arquivo copiado. Arquivo que
# você mudou, ou trocou por link, vira <nome>.ryx-bak antes de ser substituído; arquivo que saiu da
# versão nova só é apagado se não mudou. Durante a cópia o manifesto traz a marca "# incompleto" e as
# entradas antigas e novas, para que uma interrupção seja visível e possa ser refeita ou removida.
# "copy_resources plan" só lê e mostra; "copy_resources apply" grava.
copy_resources() {
  "$PYTHON" -P - "$REPO_DIR" "$DATA" "$1" "$TAG" "$ORIGIN" "$PREVIOUS" <<'EOF'
import hashlib
import os
import stat
import sys

repo, data, dry = sys.argv[1], sys.argv[2], sys.argv[3] == "plan"
tag, origin, previous = sys.argv[4:7]
TOPS = ("templates", "config")
HEADER = "# ryx: arquivos copiados pelo install.sh (sha256 e caminho relativo à pasta de dados)"
manifest = os.path.join(data, ".ryx-manifest")


def digest_of(path):
    """SHA-256 de arquivo comum; None se não existe; "" se é link, pasta ou outra coisa."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return ""
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def write(path, content):
    tmp = os.path.join(os.path.dirname(path), f".{os.path.basename(path)}.ryx-tmp")
    with open(tmp, "wb") as handle:
        handle.write(content)
    os.replace(tmp, path)


def write_manifest(lines, source):
    # A origem anterior fica até a cópia terminar: é ela que diz para onde voltar.
    head = [HEADER, f"# origem: {source}"] if source else [HEADER]
    write(manifest, ("\n".join([*head, *lines]) + "\n").encode())


def check_writable():
    """Falha ainda no plano, antes de o pip trocar o pacote."""
    path = os.path.abspath(data)
    while not os.path.lexists(path):
        path = os.path.dirname(path)
    if not os.path.isdir(path):
        sys.exit(f"erro: {path} existe e não é uma pasta")
    if not os.access(path, os.W_OK | os.X_OK):
        sys.exit(f"erro: sem permissão para gravar em {path}")


def free_name(path):
    count, name = 1, path + ".ryx-bak"
    while os.path.lexists(name):
        count += 1
        name = f"{path}.ryx-bak{count}"
    return name


def read_manifest():
    known = {}
    try:
        with open(manifest, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except FileNotFoundError:
        return known
    for line in lines:
        digest, sep, rel = line.partition("  ")
        parts = rel.split("/")
        safe = parts[0] in TOPS and not any(part in ("", ".", "..") for part in parts)
        if sep and len(digest) == 64 and safe:
            known.setdefault(rel, set()).add(digest)
    return known


def folder_is_link(rel):
    """Pasta trocada por link: gravar ou apagar ali atingiria o alvo do link."""
    parts = rel.split("/")[:-1]
    return any(os.path.islink(os.path.join(data, *parts[: i + 1])) for i in range(len(parts)))


def main():
    new = {}
    for top in TOPS:
        for root, dirs, files in os.walk(os.path.join(repo, top)):
            dirs.sort()
            for name in sorted(files):
                path = os.path.join(root, name)
                with open(path, "rb") as handle:
                    new[os.path.relpath(path, repo).replace(os.sep, "/")] = handle.read()
    if not new:
        sys.exit("erro: templates/ e config/ não estão na pasta de origem")
    if dry:
        check_writable()
    old = read_manifest()
    for rel in new:
        if folder_is_link(rel):
            sys.exit(f"erro: a pasta de {rel} em {data} é um link; não gravo através dele")
    final = {rel: hashlib.sha256(content).hexdigest() for rel, content in new.items()}
    if dry:
        print(f"{tag}copiar {len(new)} arquivo(s) de templates/ e config/ para {data}")
    else:
        os.makedirs(data, exist_ok=True)
        both = {rel: old.get(rel, set()) | {final[rel]} for rel in final}
        both.update({rel: digests for rel, digests in old.items() if rel not in final})
        pairs = [f"{item}  {rel}" for rel in both for item in sorted(both[rel])]
        write_manifest(["# incompleto", *pairs], previous)
    for rel, content in new.items():
        path = os.path.join(data, *rel.split("/"))
        current = digest_of(path)
        if current == final[rel]:
            continue
        if current is not None and current not in old.get(rel, set()):
            backup = free_name(path)
            if dry:
                print(f"{tag}guardar o seu {rel} em {backup}")
            else:
                os.rename(path, backup)
                print(f"o seu {rel} tinha mudado; guardei em {backup}")
        if not dry:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            write(path, content)
    for rel in sorted(old.keys() - final.keys()):
        path = os.path.join(data, *rel.split("/"))
        current = digest_of(path)
        if current is None:
            continue
        if folder_is_link(rel) or current not in old[rel]:
            print(f"{tag if dry else ''}mantido (saiu desta versão, mas você mudou): {rel}")
        elif dry:
            print(f"{tag}apagar {rel} (saiu desta versão)")
        else:
            os.unlink(path)
            print(f"apagado (saiu desta versão): {rel}")
    if dry:
        print(f"{tag}gravar o manifesto em {manifest}")
    else:
        write_manifest([f"{final[rel]}  {rel}" for rel in final], origin)


try:
    main()
except OSError as exc:
    sys.exit(f"erro: {exc.strerror}: {exc.filename or data}")
EOF
}

# Commit da pasta de origem, se ela for a raiz de um clone. Só lê (nem o índice do git é atualizado).
source_commit() (
  [ -e "$REPO_DIR/.git" ] && command -v git >/dev/null 2>&1 || exit 0
  unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
  sha=$(git -C "$REPO_DIR" rev-parse --verify --quiet HEAD 2>/dev/null) || exit 0
  changed=$(git --no-optional-locks -C "$REPO_DIR" status --porcelain 2>/dev/null) || changed=
  printf ', commit %s%s\n' "$sha" "${changed:+ com mudanças locais}"
)

system_name() {
  name=$(uname -s 2>/dev/null) || name=desconhecido
  if in_termux; then
    printf 'Termux (Android)\n'
  else
    case "$name" in
      Linux) printf 'Linux\n' ;;
      Darwin) printf 'macOS\n' ;;
      *) printf '%s (não testado; veja docs/reference/COMPATIBILITY.md)\n' "$name" ;;
    esac
  fi
}

# Tudo o que dá para conferir sem gravar vem antes da pergunta: origem inteira, pip, pasta de dados.
grep -q '^name = "ryx-termux-toolkit"$' "$REPO_DIR/pyproject.toml" ||
  die "o pyproject.toml de $REPO_DIR não é o do ryx"
want=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$REPO_DIR/src/ryx/__init__.py") || want=
[ -n "$want" ] || die "origem incompleta: não achei a versão em $REPO_DIR/src/ryx/__init__.py"
if [ "$USE_PIP" = 1 ]; then
  "$PYTHON" -P -c 'import importlib.util, sys; sys.exit(importlib.util.find_spec("pip") is None)' ||
    die "o $PYTHON não tem pip (Termux: pkg install python-pip; Debian/Ubuntu: apt install python3-pip, ou use um venv)"
  # Dentro de um venv o pip recusa --user; no Termux o Python já é do usuário.
  if in_termux || in_venv; then USER_FLAG=; else USER_FLAG=--user; fi
fi

MANIFEST="$DATA/.ryx-manifest"
ORIGIN="ryx $want$(source_commit)"
PREVIOUS=
UPDATE=0
if [ -f "$MANIFEST" ]; then
  UPDATE=1
  PREVIOUS=$(sed -n 's/^# origem: //p' "$MANIFEST" | head -n 1)
fi
if [ "$DRY_RUN" = 1 ]; then TAG='[simulação] '; else TAG='  - '; fi

say "plano:"
say "${TAG}sistema: $(system_name); shell: ${SHELL:-desconhecido}"
say "${TAG}origem: $ORIGIN"
if [ "$UPDATE" = 1 ]; then
  say "${TAG}atualizar por cima de: ${PREVIOUS:-versão não registrada}"
  if [ "$PREVIOUS" != "$ORIGIN" ]; then
    say "${TAG}atenção: o estado gravado pela versão nova pode não abrir na antiga; cópia antes: ryx backup create --apply"
  fi
fi
if [ "$USE_PIP" = 1 ]; then
  # Um índice com senha na URL não pode ir parar no log.
  shown_args=$(printf '%s' "${RYX_PIP_ARGS:-}" | sed 's#//[^/@ ]*@#//***@#g')
  say "${TAG}$PYTHON -P -m pip install ${USER_FLAG:+$USER_FLAG }--upgrade ${shown_args:+$shown_args }$REPO_DIR"
  say "${TAG}o pip pode baixar o setuptools para montar o pacote (nenhuma outra dependência)"
else
  say "${TAG}pular o pip (--no-pip)"
fi
copy_resources plan || die "o plano não fecha (veja o erro acima); nada foi alterado"
if [ "$RUN_DOCTOR" = 1 ]; then say "${TAG}rodar o diagnóstico (ryx doctor)"; fi
say "não mexe em: config do shell, início no boot, sua config, estado e backups"

if [ "$DRY_RUN" = 1 ]; then
  say "simulação: nada foi gravado. Para instalar: sh install.sh"
  exit 0
fi
if [ "$YES" = 1 ]; then
  say "--yes: seguindo sem perguntar"
elif [ -t 0 ]; then
  printf 'Aplicar este plano? [s/N] ' >&2
  read -r answer || { answer=; printf '\n' >&2; }
  case "$answer" in
    [sS] | [sS][iI][mM] | [yY] | [yY][eE][sS]) ;;
    *) die "cancelado; nada foi alterado" ;;
  esac
else
  say "sem terminal na entrada: seguindo sem perguntar (para só ver o plano: --dry-run)"
fi

if [ "$USE_PIP" = 1 ]; then
  # O pip monta a partir de uma cópia: o build/ que ele deixa na pasta de origem faria a próxima
  # atualização reinstalar módulos que a versão nova já não tem.
  # No Android não existe /tmp: sem TMPDIR (cron, ssh, serviço), a pasta temporária do Termux é $PREFIX/tmp.
  if [ -n "${TMPDIR:-}" ]; then TMP_BASE=$TMPDIR
  elif [ -d "${PREFIX:-}/tmp" ]; then TMP_BASE=${PREFIX:-}/tmp
  else TMP_BASE=/tmp; fi
  STAGE=$(mktemp -d "$TMP_BASE/ryx-pip.XXXXXX")
  trap 'rm -rf -- "$STAGE"' EXIT
  trap 'exit 130' HUP INT TERM
  mkdir "$STAGE/ryx" "$STAGE/tmp"
  for item in pyproject.toml README.md LICENSE src; do
    if [ -e "$REPO_DIR/$item" ]; then cp -R "$REPO_DIR/$item" "$STAGE/ryx/"; fi
  done
  rm -rf -- "$STAGE"/ryx/src/*.egg-info
  # TMPDIR dentro da nossa pasta: um pip morto no meio não deixa pastas temporárias dele para trás.
  # shellcheck disable=SC2086
  TMPDIR="$STAGE/tmp" "$PYTHON" -P -m pip install $USER_FLAG --upgrade ${RYX_PIP_ARGS:-} "$STAGE/ryx" ||
    die "o pip falhou; templates, config e manifesto não foram tocados (docs/guides/TROUBLESHOOTING.md)"
  got=$("$PYTHON" -P -m ryx --version) || die "o pip terminou, mas o ryx instalado não abre (veja o erro acima)"
  [ "$got" = "ryx $want" ] || die "o Python acha $got, esperado $want: há outro ryx na frente (veja PYTHONPATH); templates, config e manifesto não foram tocados"
  say "versão conferida: $got"
fi

copy_resources apply ||
  die "não deu para copiar templates e config para $DATA; rode o install.sh de novo${PREVIOUS:+, ou o da versão anterior ($PREVIOUS)}"
say "templates e config em: $DATA"
say "manifesto: $MANIFEST"

DOCTOR_FAILED=0
if [ "$RUN_DOCTOR" = 1 ]; then
  say "diagnóstico:"
  "$PYTHON" -P -m ryx doctor || DOCTOR_FAILED=1
fi

say "pronto. Próximo passo: ryx shell install   (simula; use --apply para gravar)"
say "para desfazer: sh uninstall.sh --dry-run (mostra) e depois sh uninstall.sh"
if [ "$UPDATE" = 1 ] && [ "$PREVIOUS" != "$ORIGIN" ]; then
  say "para voltar à versão anterior (${PREVIOUS:-não registrada}): rode o install.sh dela por cima; config e estado não voltam sozinhos"
fi
say "se 'ryx' não for achado, acrescente \$HOME/.local/bin ao PATH ou use: $PYTHON -m ryx"

if [ "$DOCTOR_FAILED" = 1 ]; then
  say "doctor reportou FALHA: corrija o que está marcado acima (docs/guides/TROUBLESHOOTING.md)"
  if [ "$STRICT" = 1 ]; then
    exit 1
  fi
fi
