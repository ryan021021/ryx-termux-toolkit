#!/usr/bin/env sh
# Testa o mesh entre DOIS Termux oficiais (imagem termux/termux-docker), sem celular: passos 5 a 12 do MVP.
#
#   sh scripts/testar-mesh-termux.sh              # testa o último commit desta cópia
#   sh scripts/testar-mesh-termux.sh --detalhes   # mostra também os comandos e as respostas de cada PASS
#
# Cada nó é um contêiner com IP, pasta pessoal, chaves e sshd do Termux (porta 8022) só dele, numa rede
# docker sem saída para fora. O ryx entra pelo install.sh, e os nós só se falam pelo IP um do outro.
# No nó A, um sitecustomize.py anota cada execução, encurta o prazo da tarefa, segura a tarefa no meio
# enquanto existir o arquivo "travar" e cria a exigência do passo 11. O nó B roda o ryx sem nenhuma troca.
# NÃO substitui dois aparelhos: os nós dividem a máquina, o kernel e o relógio; não há Android, Wi-Fi nem bateria.
# Precisa do docker e de internet (imagem e pacotes do Termux). Contêineres, rede e imagem temporária somem no fim.
# RYX_CA_BUNDLE=<arquivo>: certificados extras, para redes com proxy que inspeciona HTTPS.
# RYX_TERMUX_IMAGEM=<imagem>: outra imagem de partida; se já tiver python, git e openssh, pula o apt.
# Saída 0 = tudo passou; 1 = algum passo falhou; 2 = não deu para montar o ambiente.
# shellcheck disable=SC2329  # os passos são chamados pelo nome, em passo()
set -eu

IMAGEM=${RYX_TERMUX_IMAGEM:-termux/termux-docker:x86_64}
REPO=$(cd "$(dirname "$0")/.." && pwd)
NOME="ryx-mesh-$$"
A="$NOME-a"
B="$NOME-b"
PORTA=8022
PRAZO=30 # segundos que a execução morta segura a tarefa no nó A
TMP_T=/data/data/com.termux/files/usr/tmp
die() { printf 'erro: %s\n' "$*" >&2; exit 2; }

DETALHES=
case "${1:-}" in
  '') ;;
  --detalhes) DETALHES=1 ;;
  *) die "uso: sh scripts/testar-mesh-termux.sh [--detalhes]" ;;
esac

command -v docker >/dev/null 2>&1 || die "docker não encontrado"
docker info >/dev/null 2>&1 || die "o docker não está rodando"
[ -z "$(git -C "$REPO" status --porcelain --untracked-files=no)" ] ||
  printf 'aviso: há mudanças sem commit; elas NÃO entram no teste\n' >&2

PASTA=$(mktemp -d)
MONTADO=
limpar() {
  codigo=$?
  trap '' HUP INT TERM
  docker rm -f "$NOME-base" "$A" "$B" >/dev/null 2>&1 || true
  docker network rm "$NOME" >/dev/null 2>&1 || true
  docker rmi -f "$NOME" >/dev/null 2>&1 || true
  rm -rf -- "$PASTA"
  # Erro antes do primeiro passo é ambiente que não montou, não passo que falhou.
  if [ -z "$MONTADO" ] && [ "$codigo" = 1 ]; then codigo=2; fi
  exit "$codigo"
}
trap limpar EXIT
trap 'exit 130' HUP INT TERM

# ---- arquivos que vão para dentro dos contêineres ------------------------------------------------

git -C "$REPO" bundle create -q "$PASTA/ryx.bundle" HEAD
: >"$PASTA/ca.crt"
[ -z "${RYX_CA_BUNDLE:-}" ] || cat -- "$RYX_CA_BUNDLE" >"$PASTA/ca.crt"
printf '[core]\n# teste %s\n' "$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')" >"$PASTA/config.toml"

cat >"$PASTA/preparar.sh" <<'FIM'
set -eu
export LD_PRELOAD="$PREFIX/lib/libtermux-exec.so"
cd "$HOME"
[ ! -s "$PREFIX/tmp/ca.crt" ] || export PIP_CERT="$PREFIX/tmp/ca.crt"
if ! { command -v python && command -v git && command -v sshd; } >/dev/null 2>&1; then
  [ ! -s "$PREFIX/tmp/ca.crt" ] ||
    printf 'Acquire::https::CAInfo "%s";\n' "$PREFIX/tmp/ca.crt" >"$PREFIX/etc/apt/apt.conf.d/99ryx"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get -y -o Dpkg::Options::=--force-confnew full-upgrade
  apt-get -y install python git openssh
fi
# Os dois nós saem desta imagem: nada de identidade, pares, config ou chave de sshd pode vir junto.
rm -rf "$HOME/.local/state/ryx" "$HOME/.config/ryx" "$HOME/.ssh" "$PREFIX"/etc/ssh/ssh_host_*
git clone -q "$PREFIX/tmp/ryx.bundle" "$HOME/ryx-mesh"
sh "$HOME/ryx-mesh/install.sh" --yes --skip-doctor
FIM

# Roda um comando no ambiente de um terminal do Termux.
cat >"$PASTA/no.sh" <<'FIM'
export LD_PRELOAD="$PREFIX/lib/libtermux-exec.so"
cd "$HOME" && exec "$@"
FIM

cat >"$PASTA/sitecustomize.py" <<FIM
import time
from dataclasses import replace
from pathlib import Path

from ryx import taskqueue

here = Path.home() / "gancho"
real = taskqueue.KINDS["checksum"]


def note(word):
    with (here / "execucoes").open("a") as log:
        log.write(word + "\n")


def execute(root, args):
    note("inicio")
    while (here / "travar").exists():
        time.sleep(0.05)
    result = real.execute(root, args)
    note("fim")
    return result


needs = real.needs
if (here / "exigir").exists():
    needs = replace(needs, capabilities=("teste.ausente",))
taskqueue.KINDS["checksum"] = replace(real, execute=execute, max_runtime_seconds=$PRAZO, needs=needs)
FIM

# Estado gravado no disco do nó, lido pelo próprio ryx e não pelo texto da tela.
cat >"$PASTA/estado.py" <<'FIM'
import os
import sys
from datetime import UTC, datetime

from ryx import mesh, mesh_tasks
from ryx.core.paths import resolve_paths
from ryx.network.mesh_tasks import open_queue

paths = resolve_paths(os.environ)
what = sys.argv[1]
if what == "pares":
    print(" ".join(f"{k}:{v['state']}" for k, v in sorted(mesh.load_peers(paths).items())) or "nenhum")
elif what == "saida":  # último pedido enviado: estado e número de envios
    items = mesh_tasks.load_outbox(paths)
    print(f"{items[-1]['state']} {items[-1]['attempts']}" if items else "vazia")
else:
    tasks = open_queue(paths).list_tasks()
    last = tasks[-1] if tasks else None
    if what == "total":
        print(len(tasks))
    elif what == "fila":  # última tarefa recebida: estado, execuções e par de origem
        print(f"{last['state']} {last['attempts']} {last['origin']['peer']}" if last else "vazia")
    elif what == "prazo":  # segundos que faltam para a execução atual vencer
        left = datetime.fromisoformat(last["lease_until"]) - datetime.now(UTC)
        print(int(left.total_seconds()))
FIM

# ---- montagem ------------------------------------------------------------------------------------

printf 'commit: %s\nimagem: %s\n' "$(git -C "$REPO" rev-parse HEAD)" "$IMAGEM"
printf 'preparando o Termux (python, git, openssh e ryx)...\n'
# O proxy, se houver, só entra na instalação: vai no exec, para não ficar gravado na imagem dos nós.
docker run -d --network host --name "$NOME-base" "$IMAGEM" sleep 3600 >/dev/null ||
  die "não consegui abrir o contêiner"
for f in ryx.bundle ca.crt preparar.sh no.sh estado.py; do
  docker cp -q "$PASTA/$f" "$NOME-base:$TMP_T/$f"
done
docker exec "$NOME-base" sh -c "chmod 644 $TMP_T/ryx.bundle $TMP_T/ca.crt $TMP_T/*.sh $TMP_T/estado.py"
docker exec -u system -e HTTPS_PROXY -e https_proxy "$NOME-base" sh "$TMP_T/preparar.sh" \
  >"$PASTA/preparar.log" 2>&1 || {
  tail -20 "$PASTA/preparar.log" >&2
  die "a preparação falhou"
}
docker commit "$NOME-base" "$NOME" >/dev/null || die "não consegui guardar a imagem dos nós"
docker rm -f "$NOME-base" >/dev/null

# IP fixo, para o nó voltar no mesmo endereço, pede sub-rede escolhida: usa a primeira livre.
REDE=
for n in 31 47 83 119 173 211; do
  if docker network create --internal --subnet "10.79.$n.0/29" "$NOME" >/dev/null 2>&1; then
    REDE="10.79.$n"
    break
  fi
done
[ -n "$REDE" ] || die "não consegui criar a rede docker (sub-redes 10.79.x.0/29 ocupadas?)"
IP_A="$REDE.2"
IP_B="$REDE.3"

# em NÓ COMANDO...: roda no nó, como o usuário do Termux.
em() {
  no=$1
  shift
  docker exec -u system "$no" sh "$TMP_T/no.sh" "$@"
}
estado() { em "$1" python -P "$TMP_T/estado.py" "$2"; }

# espera_ate SEGUNDOS COMANDO...: repete até dar certo.
espera_ate() {
  resta=$(($1 * 5))
  shift
  until "$@" >/dev/null 2>&1; do
    resta=$((resta - 1))
    [ "$resta" -gt 0 ] || return 1
    sleep 0.2
  done
}

# shellcheck disable=SC2016  # quem expande é o sh do contêiner
ligar_sshd() {
  no=$1
  shift
  em "$no" sh -c 'rm -f "$HOME/sshd.log"; exec sshd -E "$HOME/sshd.log" -o LogLevel=VERBOSE "$@"' sh "$@" &&
    espera_ate 15 em "$no" sh -c 'grep -q "Server listening" "$HOME/sshd.log"'
}
# shellcheck disable=SC2016
desligar_sshd() {
  em "$1" sh -c 'pid=$(cat "$PREFIX/var/run/sshd.pid") && kill "$pid" &&
    while kill -0 "$pid" 2>/dev/null; do sleep 0.1; done'
}
no_ar() { [ "$(docker inspect -f '{{.State.Running}}' "$1")" = true ]; }
na_rede() { [ -n "$(docker inspect -f "{{with index .NetworkSettings.Networks \"$NOME\"}}{{.IPAddress}}{{end}}" "$1")" ]; }

for par in "$A $IP_A" "$B $IP_B"; do
  docker run -d --init --name "${par% *}" --network "$NOME" --ip "${par#* }" "$NOME" sleep 3600 >/dev/null ||
    die "não consegui abrir o nó ${par% *}"
  em "${par% *}" ssh-keygen -A >/dev/null 2>&1 || die "não gerei as chaves do sshd em ${par% *}"
  ligar_sshd "${par% *}" || die "o sshd do Termux não subiu em ${par% *}"
  em "${par% *}" ryx node init --apply >/dev/null || die "ryx node init falhou em ${par% *}"
done
docker cp -q "$PASTA/config.toml" "$A:$TMP_T/config.toml"
docker cp -q "$PASTA/sitecustomize.py" "$A:$TMP_T/sitecustomize.py"
docker exec "$A" sh -c "chmod 644 $TMP_T/config.toml $TMP_T/sitecustomize.py"
# shellcheck disable=SC2016
em "$A" sh -c 'mkdir -p "$HOME/gancho" "$HOME/.config/ryx" &&
  cat "$PREFIX/tmp/config.toml" >"$HOME/.config/ryx/config.toml" &&
  cat "$PREFIX/tmp/sitecustomize.py" >"$(python -c "import site; print(site.getsitepackages()[0])")/sitecustomize.py"' ||
  die "não consegui pôr o gancho do teste no nó A"
HASH=$(em "$A" sha256sum "$TMP_T/config.toml" | cut -d ' ' -f 1)
USUARIO=$(em "$A" id -un)

# O que a pessoa lê na tela de cada aparelho.
em "$A" ryx node identity >"$PASTA/id-a" || die "o nó A não mostra a identidade"
em "$B" ryx node identity >"$PASTA/id-b" || die "o nó B não mostra a identidade"
campo() { sed -n "s/^$2: //p" "$PASTA/id-$1" | sed 's/ (de .*//'; }
ID_A=$(campo a node_id)
ID_B=$(campo b node_id)
if [ -z "$ID_A" ] || [ -z "$ID_B" ] || [ "$ID_A" = "$ID_B" ] ||
  [ "$(campo a 'chave do sshd')" = "$(campo b 'chave do sshd')" ]; then
  die "os dois nós não têm identidades próprias"
fi
printf 'nó A: %s em %s:%s\nnó B: %s em %s:%s\n' "$ID_A" "$IP_A" "$PORTA" "$ID_B" "$IP_B" "$PORTA"
em "$A" python --version
em "$A" ssh -V 2>&1

# ---- conferências: escrevem no registro do passo e encerram o passo na primeira que falhar --------

falha() { printf 'FALHOU: %s\n' "$*"; exit 1; }
igual() { [ "$2" = "$3" ] || falha "$1: esperado '$2', veio '$3'"; }
contem() {
  case "$SAIDA" in
    *"$1"*) ;;
    *) falha "a saída não traz: $1" ;;
  esac
}
# roda CÓDIGO COMANDO...: guarda a saída em SAIDA e confere o código de saída.
roda() {
  quer=$1
  shift
  printf '$ %s\n' "$*"
  codigo=0
  SAIDA=$("$@" 2>&1) || codigo=$?
  printf '%s\n' "$SAIDA"
  igual "código de saída" "$quer" "$codigo"
}
# "nenhuma" vem do nó: se a leitura falhar, a resposta vazia não passa por "não rodou".
# shellcheck disable=SC2016  # quem expande é o sh do contêiner
execucoes() { em "$A" sh -c 'if [ -s gancho/execucoes ]; then echo $(cat gancho/execucoes); else echo nenhuma; fi'; }
marca() { em "$A" touch "gancho/$1" || falha "não criei o arquivo $1"; }
desmarca() { em "$A" rm -f "gancho/$1" || falha "não apaguei o arquivo $1"; }
enviar() { em "$B" ryx node submit "$ID_A" checksum config.toml --apply; }

# parear AQUI LÁ ID_LÁ NOME IP DIGITAL
parear() {
  em "$1" ryx node pair "$3" "$4" --pubkey "$(campo "$2" chave)" --fingerprint "$6" \
    --host "$5" --port "$PORTA" --user "$USUARIO" --host-key "$(campo "$2" 'chave do sshd')" --apply --yes
}

# Deixa o cenário limpo para o próximo passo, mesmo que o anterior tenha parado no meio.
arrumar() {
  no_ar "$A" || docker start "$A" >/dev/null || return 1
  na_rede "$A" || docker network connect --ip "$IP_A" "$NOME" "$A" || return 1
  em "$A" rm -f gancho/travar gancho/exigir || return 1
  desligar_sshd "$A" >/dev/null 2>&1 || true
  ligar_sshd "$A" || return 1
  em "$A" sh -c ': >gancho/execucoes'
}

# Deixa um pedido de B parado no meio da execução em A. O pid do envio fica em ENVIO.
segurar_tarefa() {
  marca travar
  enviar >"$PASTA/envio" 2>&1 &
  ENVIO=$!
  espera_ate 20 em "$A" grep -q inicio gancho/execucoes || falha "a tarefa não começou em A"
  igual "tarefa em A" "RUNNING 1 $ID_B" "$(estado "$A" fila)"
  kill -0 "$ENVIO" 2>/dev/null || falha "B terminou antes de A responder: $(cat "$PASTA/envio")"
}
fim_do_envio() {
  codigo=0
  wait "$ENVIO" || codigo=$?
  SAIDA=$(cat "$PASTA/envio")
  printf '%s\n' "$SAIDA"
  igual "código do envio" 0 "$codigo"
}
resultado_certo() {
  contem SUCCEEDED
  contem "sha256: $HASH"
}

# ---- os passos -----------------------------------------------------------------------------------

passo_5() {
  digital_a=$(campo a 'impressão digital')
  digital_b=$(campo b 'impressão digital')
  # Impressão digital que não é a da tela do outro aparelho: não pareia.
  roda 1 parear "$A" b "$ID_B" no-b "$IP_B" "$digital_a"
  contem "impressão digital não confere"
  igual "pares de A" nenhum "$(estado "$A" pares)"
  roda 0 parear "$A" b "$ID_B" no-b "$IP_B" "$digital_b"
  roda 0 parear "$B" a "$ID_A" no-a "$IP_A" "$digital_a"
  igual "pares de A" "$ID_B:AUTHORIZED" "$(estado "$A" pares)"
  igual "pares de B" "$ID_A:AUTHORIZED" "$(estado "$B" pares)"
}

passo_6() {
  roda 0 em "$A" ryx node check "$ID_B"
  contem ONLINE
  roda 0 em "$B" ryx node check "$ID_A"
  contem ONLINE
  roda 0 em "$A" ryx node call "$ID_B" status
  contem "node_id: $ID_B"
  roda 0 em "$B" ryx node call "$ID_A" status
  contem "node_id: $ID_A"
  em "$A" grep -q "Accepted publickey for $USUARIO from $IP_B " sshd.log || falha "A não viu B chegar por $IP_B"
  em "$B" grep -q "Accepted publickey for $USUARIO from $IP_A " sshd.log || falha "B não viu A chegar por $IP_A"
  # Pareado não é liberado: sem grant, A recusa e nada roda.
  roda 1 enviar
  contem "não liberada"
  igual "tarefas em A" 0 "$(estado "$A" total)"
  # A chave do par não abre shell: qualquer comando pedido cai no RPC do ryx.
  # shellcheck disable=SC2016
  roda 1 em "$B" sh -c 'echo x | ssh -F /dev/null -i "$HOME/.local/state/ryx/mesh/id_ed25519" -o BatchMode=yes \
    -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -p "$1" "$2" "echo ABRIU-SHELL"' sh "$PORTA" "$USUARIO@$IP_A"
  contem '"ok": false'
  case "$SAIDA" in *ABRIU-SHELL*) falha "a chave do par abriu um shell em A" ;; esac
  # Outro aparelho no mesmo IP, com outra chave de sshd: B não fala com ele.
  em "$A" ssh-keygen -q -t ed25519 -N '' -f impostor || falha "não gerei a chave do impostor"
  desligar_sshd "$A" || falha "o sshd de A não parou"
  ligar_sshd "$A" -h "$(em "$A" pwd)/impostor" || falha "o sshd impostor não subiu"
  roda 1 em "$B" ryx node check "$ID_A"
  contem "Host key verification failed"
  igual "execuções em A" nenhuma "$(execucoes)"
}

passo_7() {
  roda 0 em "$A" ryx node grant "$ID_B" checksum --apply --yes
  if em "$B" test -e .config/ryx/config.toml; then falha "o arquivo da tarefa existe em B; o teste não provaria nada"; fi
  roda 0 enviar
  printf '%s\n' "$SAIDA" >"$PASTA/resposta"
  igual "tarefa em A" "SUCCEEDED 1 $ID_B" "$(estado "$A" fila)"
  igual "execuções em A" "inicio fim" "$(execucoes)"
}

passo_8() {
  SAIDA=$(cat "$PASTA/resposta") || falha "o passo 7 não deixou resposta"
  printf '%s\nesperado (sha256sum do Termux em A): %s\n' "$SAIDA" "$HASH"
  resultado_certo
  igual "fila de saída de B" "SUCCEEDED 1" "$(estado "$B" saida)"
}

passo_9_worker() {
  segurar_tarefa
  docker kill "$A" >/dev/null || falha "não derrubei o nó A"
  if no_ar "$A"; then falha "o nó A continua no ar"; fi
  fim_do_envio
  contem PENDING
  igual "fila de saída de B" "PENDING 1" "$(estado "$B" saida)"
  roda 1 em "$B" ryx node check "$ID_A"
  contem OFFLINE
}

passo_10_worker() {
  # A volta. Antes de vencer o prazo da execução morta, repetir o pedido não abre outra.
  docker start "$A" >/dev/null || falha "o nó A não voltou"
  desmarca travar
  ligar_sshd "$A" || falha "o sshd de A não voltou"
  igual "tarefa em A" "RUNNING 1 $ID_B" "$(estado "$A" fila)"
  roda 0 em "$B" ryx node sync --apply
  resta=$(estado "$A" prazo)
  [ "$resta" -gt 0 ] || falha "máquina lenta: o prazo venceu antes da prova"
  contem "ainda RUNNING no par"
  igual "fila de saída de B" "PENDING 2" "$(estado "$B" saida)"
  igual "execuções em A" "inicio" "$(execucoes)"
  # Vencido o prazo, o mesmo pedido termina: a execução que morreu e a que valeu.
  sleep $((resta + 2))
  roda 0 em "$B" ryx node sync --apply
  resultado_certo
  igual "fila de saída de B" "SUCCEEDED 3" "$(estado "$B" saida)"
  igual "tarefa em A" "SUCCEEDED 2 $ID_B" "$(estado "$A" fila)"
  roda 0 em "$B" ryx node sync --apply
  contem "nada pendente"
  igual "execuções em A" "inicio inicio fim" "$(execucoes)"
}

passo_9_rede() {
  segurar_tarefa
  docker network disconnect "$NOME" "$A" || falha "não soltei a rede de A"
  if na_rede "$A"; then falha "o nó A continua na rede"; fi
  # A termina sozinho, e a resposta não tem por onde voltar.
  desmarca travar
  espera_ate 15 em "$A" grep -q fim gancho/execucoes || falha "A não terminou sem rede"
  sleep 1
  igual "tarefa em A" "SUCCEEDED 1 $ID_B" "$(estado "$A" fila)"
  kill -0 "$ENVIO" 2>/dev/null || falha "B terminou com a rede solta, antes do prazo: $(cat "$PASTA/envio")"
  fim_do_envio
  contem PENDING
  contem "não respondeu em"
  igual "fila de saída de B" "PENDING 1" "$(estado "$B" saida)"
  roda 1 em "$B" ryx node check "$ID_A"
  contem OFFLINE
}

passo_10_rede() {
  docker network connect --ip "$IP_A" "$NOME" "$A" || falha "não religuei a rede de A"
  roda 0 em "$B" ryx node sync --apply
  resultado_certo
  igual "fila de saída de B" "SUCCEEDED 2" "$(estado "$B" saida)"
  # O mesmo pedido chegou duas vezes e rodou uma.
  igual "execuções em A" "inicio fim" "$(execucoes)"
  igual "tarefa em A" "SUCCEEDED 1 $ID_B" "$(estado "$A" fila)"
  roda 0 em "$B" ryx node check "$ID_A"
  contem ONLINE
}

passo_11() {
  antes=$(estado "$A" total) || falha "não li a fila de A"
  marca exigir
  roda 1 enviar
  contem "este nó não aceita agora: teste.ausente está"
  # Recusa definitiva: não fica pendente, não entra na fila de A e não roda.
  igual "fila de saída de B" "FAILED 1" "$(estado "$B" saida)"
  igual "tarefas em A" "$antes" "$(estado "$A" total)"
  igual "execuções em A" nenhuma "$(execucoes)"
  roda 0 em "$B" ryx node sync --apply
  contem "nada pendente"
  desmarca exigir
  roda 0 enviar
  resultado_certo
}

passo_12() {
  roda 0 enviar
  resultado_certo
  antes=$(estado "$A" total) || falha "não li a fila de A"
  em "$A" cp .ssh/authorized_keys chaves-antes || falha "não copiei o authorized_keys"
  roda 0 em "$A" ryx node revoke "$ID_B" --apply
  igual "pares de A" "$ID_B:REVOKED" "$(estado "$A" pares)"
  roda 1 em "$B" ryx node check "$ID_A"
  contem "Permission denied"
  # Nem depois de o aparelho A reiniciar.
  docker kill "$A" >/dev/null || falha "não derrubei o nó A"
  docker start "$A" >/dev/null || falha "o nó A não voltou"
  ligar_sshd "$A" || falha "o sshd de A não voltou"
  roda 1 em "$B" ryx node check "$ID_A"
  contem "Permission denied"
  roda 0 enviar
  contem PENDING
  # Alguém devolve a linha à mão: o sshd aceita, e o ryx de A recusa assim mesmo.
  em "$A" cp chaves-antes .ssh/authorized_keys || falha "não devolvi a linha"
  roda 1 em "$B" ryx node check "$ID_A"
  contem "par não autorizado"
  roda 0 em "$B" ryx node sync --apply
  igual "fila de saída de B" "PENDING 2" "$(estado "$B" saida)"
  igual "tarefas em A" "$antes" "$(estado "$A" total)"
  igual "execuções em A" "inicio fim" "$(execucoes)"
  # E A também não chama mais B.
  roda 1 em "$A" ryx node call "$ID_B" ping
  contem "não autorizado"
}

MONTADO=1
status=0
# passo FUNÇÃO DEPENDE TEXTO: DEPENDE é o passo sem o qual este não prova nada ("-" se nenhum).
# Os passos 8 e 10 continuam a cena do anterior; os outros começam com o cenário arrumado.
passo() {
  if [ "$2" != - ] && [ ! -e "$PASTA/$2.ok" ]; then
    printf 'NOT RUN %s (depende de um passo que falhou)\n' "$3"
    status=1
    return
  fi
  codigo=0
  (
    case "$1" in
      passo_8 | passo_10_*) ;;
      *) arrumar || falha "não consegui arrumar o cenário" ;;
    esac
    "$1"
  ) >"$PASTA/$1.log" 2>&1 || codigo=$?
  if [ "$codigo" = 0 ]; then
    : >"$PASTA/$1.ok"
    printf 'PASS %s\n' "$3"
    [ -z "$DETALHES" ] || sed 's/^/  /' "$PASTA/$1.log"
  else
    status=1
    printf 'FAIL %s\n' "$3"
    sed 's/^/  /' "$PASTA/$1.log"
  fi
}

passo passo_5 - "5. parear nos dois sentidos, e digital errada não pareia"
passo passo_6 passo_5 "6. conferir identidade e permissões: sem grant, sem shell e sem impostor"
passo passo_7 passo_5 "7. enviar tarefa pela rede"
passo passo_8 passo_7 "8. receber e validar o resultado"
passo passo_9_worker passo_7 "9. worker desligado no meio: pedido fica pendente"
passo passo_10_worker passo_9_worker "10. worker de volta: não roda em dobro no prazo e termina depois"
passo passo_9_rede passo_7 "9. rede solta no meio: pedido fica pendente"
passo passo_10_rede passo_9_rede "10. rede de volta: entrega o resultado sem rodar de novo"
passo passo_11 passo_7 "11. tarefa incompatível rejeitada (exigência posta pelo teste)"
passo passo_12 passo_7 "12. par revogado não reconecta"
exit "$status"
