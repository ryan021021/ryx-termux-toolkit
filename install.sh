#!/usr/bin/env sh
# Instala o ryx para o usuário atual (sem root). Pode rodar de novo: o resultado é o mesmo.
#   sh install.sh [--dry-run] [--no-pip] [--skip-doctor] [--strict]
# Variáveis: PYTHON (padrão python3), RYX_HOME (isola tudo numa pasta), RYX_PIP_ARGS.
# O python roda com -P (3.11+): a pasta atual não entra no sys.path, então um ryx/ plantado
# ali não vira o "ryx" importado; PYTHONPATH continua valendo (modo --no-pip com PYTHONPATH=src).
set -eu

REPO_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
PYTHON=${PYTHON:-python3}
DRY_RUN=0
USE_PIP=1
RUN_DOCTOR=1
STRICT=0

usage() {
  cat <<'EOF'
Uso: sh install.sh [opções]
  --dry-run       só mostra o que faria (não grava nada)
  --no-pip        não instala o pacote; só copia templates/config e roda o doctor
                  (para desenvolvimento: use com PYTHONPATH=src)
  --skip-doctor   não roda o diagnóstico no fim
  --strict        sai com 1 se o diagnóstico (doctor) reportar FALHA
  -h, --help      esta ajuda
EOF
}

say() { printf '%s\n' "$*"; }
die() { printf 'erro: %s\n' "$*" >&2; exit 1; }

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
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
  [ -n "${TERMUX_VERSION:-}" ] || case "${PREFIX:-}" in *com.termux*) return 0 ;; esac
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

if [ "$USE_PIP" = 1 ]; then
  # Dentro de um venv o pip recusa --user; no Termux o Python já é do usuário.
  if in_termux || in_venv; then USER_FLAG=; else USER_FLAG=--user; fi
  if [ "$DRY_RUN" = 1 ]; then
    say "[simulação] $PYTHON -P -m pip install ${USER_FLAG:+$USER_FLAG }--upgrade ${RYX_PIP_ARGS:-} $REPO_DIR"
  else
    # O pip monta a partir de uma cópia: o build/ que ele deixa na pasta de origem faria a próxima
    # atualização reinstalar módulos que a versão nova já não tem.
    STAGE=$(mktemp -d "${TMPDIR:-/tmp}/ryx-pip.XXXXXX")
    trap 'rm -rf -- "$STAGE"' EXIT
    trap 'exit 130' HUP INT TERM
    for item in pyproject.toml README.md LICENSE src; do
      if [ -e "$REPO_DIR/$item" ]; then cp -R "$REPO_DIR/$item" "$STAGE/"; fi
    done
    rm -rf -- "$STAGE"/src/*.egg-info
    # shellcheck disable=SC2086
    "$PYTHON" -P -m pip install $USER_FLAG --upgrade ${RYX_PIP_ARGS:-} "$STAGE" ||
      die "o pip falhou; templates, config e manifesto não foram tocados (docs/TROUBLESHOOTING.md)"
    got=$("$PYTHON" -P -m ryx --version) || die "o pip terminou, mas o ryx instalado não abre (veja o erro acima)"
    want=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$REPO_DIR/src/ryx/__init__.py")
    [ "$got" = "ryx $want" ] || die "o Python acha $got, esperado $want: há outro ryx na frente (veja PYTHONPATH)"
    say "versão conferida: $got"
  fi
else
  say "pulando o pip (--no-pip)"
fi

# Cópia de templates/ e config/ com manifesto (v2.1 §21): SHA-256 de cada arquivo copiado. Arquivo que
# você mudou, ou trocou por link, vira <nome>.ryx-bak antes de ser substituído; arquivo que saiu da
# versão nova só é apagado se não mudou. Durante a cópia o manifesto traz a marca "# incompleto" e as
# entradas antigas e novas, para que uma interrupção seja visível e possa ser refeita ou removida.
MANIFEST="$DATA/.ryx-manifest"
"$PYTHON" -P - "$REPO_DIR" "$DATA" "$DRY_RUN" <<'EOF' || die "não deu para copiar templates e config para $DATA; rode o install.sh de novo"
import hashlib
import os
import stat
import sys

repo, data, dry = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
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


def write_manifest(lines):
    write(manifest, ("\n".join([HEADER, *lines]) + "\n").encode())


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
    old = read_manifest()
    for rel in new:
        if folder_is_link(rel):
            sys.exit(f"erro: a pasta de {rel} em {data} é um link; não gravo através dele")
    final = {rel: hashlib.sha256(content).hexdigest() for rel, content in new.items()}
    if dry:
        print(f"[simulação] copiar {len(new)} arquivo(s) de templates/ e config/ para {data}")
    else:
        os.makedirs(data, exist_ok=True)
        both = {rel: old.get(rel, set()) | {final[rel]} for rel in final}
        both.update({rel: digests for rel, digests in old.items() if rel not in final})
        pairs = [f"{item}  {rel}" for rel in both for item in sorted(both[rel])]
        write_manifest(["# incompleto", *pairs])
    for rel, content in new.items():
        path = os.path.join(data, *rel.split("/"))
        current = digest_of(path)
        if current == final[rel]:
            continue
        if current is not None and current not in old.get(rel, set()):
            backup = free_name(path)
            if dry:
                print(f"[simulação] guardar o seu {rel} em {backup}")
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
            print(f"mantido (saiu desta versão, mas você mudou): {rel}")
        elif dry:
            print(f"[simulação] apagar {rel} (saiu desta versão)")
        else:
            os.unlink(path)
            print(f"apagado (saiu desta versão): {rel}")
    if dry:
        print(f"[simulação] gravar o manifesto em {manifest}")
    else:
        write_manifest([f"{final[rel]}  {rel}" for rel in final])


try:
    main()
except OSError as exc:
    sys.exit(f"erro: {exc.strerror}: {exc.filename or data}")
EOF
if [ "$DRY_RUN" = 0 ]; then
  say "templates e config em: $DATA"
  say "manifesto: $MANIFEST"
fi

DOCTOR_FAILED=0
if [ "$RUN_DOCTOR" = 1 ] && [ "$DRY_RUN" = 0 ]; then
  say "diagnóstico:"
  "$PYTHON" -P -m ryx doctor || DOCTOR_FAILED=1
fi

say "pronto. Próximo passo: ryx shell install   (simula; use --apply para gravar)"
say "para desfazer: sh uninstall.sh --dry-run (mostra) e depois sh uninstall.sh"
say "se 'ryx' não for achado, acrescente \$HOME/.local/bin ao PATH ou use: $PYTHON -m ryx"

if [ "$DOCTOR_FAILED" = 1 ]; then
  say "doctor reportou FALHA: corrija o que está marcado acima (docs/TROUBLESHOOTING.md)"
  if [ "$STRICT" = 1 ]; then
    exit 1
  fi
fi
