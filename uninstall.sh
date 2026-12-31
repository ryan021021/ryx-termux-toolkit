#!/usr/bin/env sh
# Desfaz a instalação do ryx. Config, estado e backups ficam; só --purge --yes apaga os recursos copiados
# (templates/ e config/ dentro da pasta de dados; o resto da pasta, como backups/, nunca é tocado).
#   sh uninstall.sh [--dry-run] [--no-pip] [--purge] [--yes]
# O python roda com -P (3.11+): a pasta atual não entra no sys.path, então um ryx/ plantado
# ali não vira o "ryx" importado; PYTHONPATH continua valendo.
set -eu

PYTHON=${PYTHON:-python3}
DRY_RUN=0
USE_PIP=1
PURGE=0
YES=0

usage() {
  cat <<'EOF'
Uso: sh uninstall.sh [opções]
  --dry-run   só mostra o que faria
  --no-pip    não desinstala o pacote Python
  --purge     apaga o que o install.sh copiou para a pasta de dados e não mudou depois,
              pelo manifesto (exige --yes)
  --yes       confirma o --purge
  -h, --help  esta ajuda
Sempre: remove o bloco do ryx do ~/.bashrc e ~/.zshrc (com backup, via 'ryx shell uninstall')
        e os scripts de boot do ryx, se existirem e não tiverem mudado.
Serviços que você cadastrou com 'ryx server create' continuam: tire antes com 'ryx server remove'.
O token do bot do Telegram também fica: apague antes com 'ryx bot remove'.
O token do Colab também: apague antes com 'ryx ai colab-remove'.
Nunca apaga: config do usuário, estado nem backups.
Sai com 1 se alguma parte não pôde ser removida (a saída diz qual).
EOF
}

say() { printf '%s\n' "$*"; }
die() { printf 'erro: %s\n' "$*" >&2; exit 1; }

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --no-pip) USE_PIP=0 ;;
    --purge) PURGE=1 ;;
    --yes) YES=1 ;;
    -h | --help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done

if [ "$PURGE" = 1 ] && [ "$YES" = 0 ] && [ "$DRY_RUN" = 0 ]; then
  die "--purge apaga arquivos; confirme com --yes (ou veja antes com --dry-run)"
fi

# Caminho físico (sem symlink nem barra final); se a pasta não existe, devolve como veio.
real_path() {
  (CDPATH='' cd -P -- "$1" 2>/dev/null && pwd -P) || printf '%s\n' "$1"
}

run() {
  if [ "$DRY_RUN" = 1 ]; then
    say "[simulação] $*"
  else
    "$@"
  fi
}

if [ -n "${RYX_HOME:-}" ]; then
  DATA="$RYX_HOME/data"
else
  DATA="${XDG_DATA_HOME:-$HOME/.local/share}/ryx"
fi

INCOMPLETE=0
pending() { printf 'aviso: %s\n' "$*" >&2; INCOMPLETE=1; }

has_block() { [ -f "$1" ] && grep -q '^# >>> ryx >>>' "$1"; }

AVISO_BOOT="não tirei o script de boot; se ele existir, apague à mão: ~/.termux/boot"
if [ "$DRY_RUN" = 1 ]; then APPLY=; else APPLY=--apply; fi
if command -v "$PYTHON" >/dev/null 2>&1 && "$PYTHON" -P -c 'import ryx' >/dev/null 2>&1; then
  # Primeiro os arquivos de shell.rc_files; depois o ~/.bashrc e o ~/.zshrc que ainda tiverem o bloco
  # (o `ryx shell install --shell zsh` grava no ~/.zshrc sem ele estar na config).
  # shellcheck disable=SC2086
  done_rc=$("$PYTHON" -P -m ryx shell uninstall $APPLY) ||
    say "aviso: não deu para ler shell.rc_files; vou conferir só o ~/.bashrc e o ~/.zshrc; se você usa outro arquivo, olhe à mão."
  [ -z "$done_rc" ] || say "$done_rc"
  for kind in bash zsh; do
    rc="$HOME/.${kind}rc"
    has_block "$rc" || continue
    if [ "$DRY_RUN" = 1 ]; then
      case "$done_rc" in *"bloco de $rc "*) continue ;; esac
    fi
    # shellcheck disable=SC2086
    "$PYTHON" -P -m ryx shell uninstall --shell "$kind" $APPLY || true
  done
  # shellcheck disable=SC2086
  "$PYTHON" -P -m ryx automation boot remove $APPLY || say "$AVISO_BOOT/ryx-tasks"
  # shellcheck disable=SC2086
  "$PYTHON" -P -m ryx server boot remove $APPLY || say "$AVISO_BOOT/ryx-server"
else
  say "ryx não está importável; não dá para remover o bloco do shell por ele"
fi
if [ "$DRY_RUN" = 0 ]; then
  for rc in "$HOME/.bashrc" "$HOME/.zshrc"; do
    if has_block "$rc"; then
      pending "o bloco do ryx continua em $rc; apague à mão o trecho entre '# >>> ryx >>>' e '# <<< ryx <<<'"
    fi
  done
fi
if [ -f "$HOME/.ssh/authorized_keys" ] && grep -q '^# >>> ryx mesh >>>' "$HOME/.ssh/authorized_keys"; then
  say "aviso: há pares do mesh em ~/.ssh/authorized_keys, e este script não mexe nesse arquivo."
  say "       Sem o pacote a chave deles não roda nada, mas a linha fica: revogue antes com 'ryx node revoke ID --apply'"
  say "       ou apague à mão o trecho entre '# >>> ryx mesh >>>' e '# <<< ryx mesh <<<'."
fi

if [ "$USE_PIP" = 1 ]; then
  # Python do sistema (PEP 668): quem instalou com --break-system-packages precisa dele para remover.
  case " ${RYX_PIP_ARGS:-} " in *" --break-system-packages "*) BREAK=--break-system-packages ;; *) BREAK= ;; esac
  # shellcheck disable=SC2086
  run "$PYTHON" -P -m pip uninstall -y $BREAK ryx-termux-toolkit ||
    pending "o pip não removeu o pacote ryx-termux-toolkit (veja o erro acima)"
fi

if [ "$PURGE" = 1 ]; then
  # Trava de segurança: só mexe na pasta de dados do ryx (…/ryx, ou RYX_HOME/data), nunca em algo genérico.
  case "$DATA" in
    "" | / | "$HOME" | "$HOME"/) die "caminho de dados suspeito, não vou apagar: '$DATA'" ;;
  esac
  if [ -n "${RYX_HOME:-}" ]; then
    real_ryx_home=$(real_path "$RYX_HOME")
    real_home=$(real_path "$HOME")
    case "$real_ryx_home" in
      / | "$real_home") die "RYX_HOME suspeito, não vou apagar nada: '$RYX_HOME'" ;;
    esac
  else
    case "$DATA" in
      */ryx) ;;
      *) die "caminho de dados suspeito, não vou apagar: $DATA" ;;
    esac
  fi
  # Fora do RYX_HOME a pasta de dados também guarda backups/: apaga só o que o install.sh copiou,
  # pelo manifesto, e só o arquivo que ainda bate com o SHA-256 gravado (v2.1 §21: conservador).
  command -v "$PYTHON" >/dev/null 2>&1 || die "--purge precisa do $PYTHON para ler o manifesto"
  "$PYTHON" -P - "$DATA" "$DRY_RUN" <<'EOF' || die "não deu para aplicar o manifesto em $DATA"
import hashlib
import os
import stat
import sys

data, dry = sys.argv[1], sys.argv[2] == "1"
tag = "[simulação] " if dry else ""
manifest = os.path.join(data, ".ryx-manifest")
if not os.path.isfile(manifest):
    print(f"sem manifesto em {manifest}: nada apagado em templates/ e config/")
    print("(instalação antiga: rode install.sh de novo para gerar o manifesto, ou apague à mão)")
    sys.exit(0)
real_data = os.path.realpath(data)
removed, kept = [], []
known = {}
with open(manifest, encoding="utf-8") as handle:
    entries = [line.rstrip("\n") for line in handle]
for line in entries:
    if not line or line.startswith("#"):
        continue
    digest, sep, rel = line.partition("  ")
    parts = rel.split("/")
    if (
        not sep
        or len(digest) != 64
        or parts[0] not in ("templates", "config")
        or any(part in ("", ".", "..") for part in parts)
    ):
        print(f"linha estranha no manifesto, ignorada: {line!r}")
        continue
    # Depois de uma instalação interrompida o mesmo arquivo tem o SHA-256 antigo e o novo.
    known.setdefault(rel, set()).add(digest)
for rel, digests in known.items():
    path = os.path.join(data, *rel.split("/"))
    folder, name = os.path.split(path)
    inside = os.path.realpath(folder).startswith(real_data + os.sep)
    leftover = os.path.join(folder, f".{name}.ryx-tmp")
    if inside and not dry and os.path.isfile(leftover):
        os.unlink(leftover)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        continue
    if not stat.S_ISREG(info.st_mode) or not inside:
        kept.append(rel)
        continue
    with open(path, "rb") as handle:
        if hashlib.sha256(handle.read()).hexdigest() not in digests:
            kept.append(rel)
            continue
    removed.append(rel)
    if not dry:
        os.unlink(path)
if not dry:
    for top in ("templates", "config"):
        base = os.path.join(data, top)
        if os.path.islink(base) or not os.path.isdir(base):
            continue
        for root, _dirs, _files in os.walk(base, topdown=False):
            if not os.listdir(root):
                os.rmdir(root)
if dry:
    for rel in removed:
        print(f"{tag}apagar {rel}")
print(f"{tag}apagados {len(removed)} arquivo(s) de templates/ e config/, pelo manifesto")
for rel in kept:
    print(f"mantido (mudou depois da instalação): {rel}")
if not kept:
    print(f"{tag}apagado o manifesto {manifest}")
    if not dry:
        os.unlink(manifest)
EOF
  if [ "$DRY_RUN" = 1 ]; then
    say "[simulação] rmdir $DATA (só se ficar vazia)"
  else
    rmdir -- "$DATA" 2>/dev/null || true
  fi
else
  say "recursos mantidos em: $DATA (use --purge --yes para apagar)"
fi
say "config, estado (com os tokens do Telegram e do Colab, se houver) e backups não foram tocados."
if [ "$INCOMPLETE" = 1 ]; then
  say "remoção incompleta: veja os avisos acima."
  exit 1
fi
