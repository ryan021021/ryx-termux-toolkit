#!/data/data/com.termux/files/usr/bin/sh
# Prepara o servidor Kraken neste Termux. Quem escreve o endereço, a soma e a versão é o app.
# Pode rodar de novo: atualiza o Kraken e deixa o resto como está.
umask 077

diz() { printf '\n\033[1;32m%s\033[0m\n' "$*"; }
para() { printf '\n\033[1;31mParei: %s\033[0m\n' "$*" >&2; exit 1; }

# Conta ao app em que passo está; sem resposta, segue igual
passo() { curl -s -m 3 -o /dev/null "$endereco/passo/$1" || :; }

deixa_o_app_mandar() {
  arquivo=$HOME/.termux/termux.properties
  mkdir -p "$HOME/.termux"
  [ -e "$arquivo" ] || : > "$arquivo"
  grep -qE '^[[:space:]]*allow-external-apps[[:space:]]*[=:][[:space:]]*true[[:space:]]*$' "$arquivo" && return 0
  cp -p "$arquivo" "$arquivo.antes-do-kraken"
  { grep -vE '^[[:space:]]*allow-external-apps[[:space:]]*[=:]' "$arquivo.antes-do-kraken" || :
    printf 'allow-external-apps = true\n'; } > "$arquivo"
  termux-reload-settings 2>/dev/null || :
}

instala_programas() {
  falta=
  command -v python >/dev/null || falta="$falta python"
  command -v git >/dev/null || falta="$falta git"
  [ -d "$PREFIX/share/termux-services" ] || [ -e "$PREFIX/etc/profile.d/start-services.sh" ] || falta="$falta termux-services"
  [ -n "$falta" ] || return 0
  diz "Instalando$falta. Leva alguns minutos."
  export DEBIAN_FRONTEND=noninteractive
  if ! command -v python >/dev/null; then
    # Termux recém-instalado: os pacotes de fábrica precisam combinar com os de hoje
    pkg update -y </dev/null || return 1
    apt-get -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold full-upgrade </dev/null || return 1
  fi
  # shellcheck disable=SC2086
  pkg install -y $falta </dev/null
}

poe_o_kraken() {
  casa=$HOME/ryx-app
  [ "$(cat "$casa/.kraken" 2>/dev/null)" != "$versao" ] || { diz "O Kraken já está nesta versão."; return 0; }
  rm -rf "$casa.novo"
  mkdir "$casa.novo" || return 1
  tar xzf "$pacote" -C "$casa.novo" || return 1
  printf '%s\n' "$versao" > "$casa.novo/.kraken"
  PYTHONPATH="$casa.novo/src" python -P -m ryx --version || return 1
  if [ -e "$casa" ]; then
    rm -rf "$casa.anterior"
    mv "$casa" "$casa.anterior" || return 1
    trocou=sim
  fi
  mv "$casa.novo" "$casa"
}

poe_o_comando() {
  comando=$PREFIX/bin/ryx
  if [ -e "$comando" ] && ! grep -q 'ryx-app/src' "$comando"; then
    para "já existe outro comando ryx em $comando. Não mexi nele."
  fi
  printf '#!%s\nPYTHONPATH=%s exec python -P -m ryx "$@"\n' "$PREFIX/bin/sh" "$HOME/ryx-app/src" > "$comando.novo" &&
    chmod 755 "$comando.novo" && mv "$comando.novo" "$comando"
}

no_ar() {
  # Qualquer resposta serve: sem entrar, o painel responde 401
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
    curl -s -m 3 -o /dev/null http://127.0.0.1:8765/ && return 0
    sleep 1
  done
  return 1
}

religa() {
  # Já estavam no ar com o código de antes. Os outros do Kraken, só se a pessoa os deixou ligados.
  for nome in painel guarda; do sv restart "$SVDIR/$nome" >/dev/null 2>&1 || :; done
  for nome in bot agentes ajudante; do
    grep -qs 'ryx-app/src' "$SVDIR/$nome/run" || continue
    case "$(sv status "$SVDIR/$nome" 2>/dev/null)" in run:*) sv restart "$SVDIR/$nome" >/dev/null 2>&1 || : ;; esac
  done
}

volta_atras() {
  # Versão nova que não sobe não pode deixar o celular sem servidor
  [ "$trocou" = sim ] || return 1
  rm -rf "$HOME/ryx-app.falhou"
  mv "$HOME/ryx-app" "$HOME/ryx-app.falhou" && mv "$HOME/ryx-app.anterior" "$HOME/ryx-app" || return 1
  religa
  no_ar
}

principal() {
  trocou=nao
  endereco='@ENDERECO@' soma='@SOMA@' versao='@VERSAO@'
  case "${PREFIX:-}" in */com.termux/files/usr) ;; *) para "isto só roda dentro do Termux" ;; esac
  pacote=$(mktemp "$PREFIX/tmp/kraken.XXXXXX") || para "sem espaço para começar"
  trap 'rm -f -- "$pacote"' EXIT
  diz "Buscando o Kraken no app"
  curl -fsS "$endereco/kraken.tgz" -o "$pacote" || para "o app não respondeu. Volte ao Kraken e toque de novo em Copiar."
  printf '%s  %s\n' "$soma" "$pacote" | sha256sum -c - >/dev/null 2>&1 || para "o pacote veio incompleto. Tente de novo."
  passo 1
  instala_programas || para "o Termux não instalou os programas. Confira a internet e cole a linha de novo."
  passo 2
  poe_o_kraken || para "o Kraken não abriu neste aparelho. O que havia antes continua no lugar."
  poe_o_comando || para "não consegui gravar o comando ryx"
  deixa_o_app_mandar || para "não consegui mudar o termux.properties"
  # Num Termux novo o supervisor só ligaria na próxima abertura
  # shellcheck disable=SC1091
  [ ! -e "$PREFIX/etc/profile.d/start-services.sh" ] || . "$PREFIX/etc/profile.d/start-services.sh" >/dev/null 2>&1 || :
  export SVDIR="$PREFIX/var/service"
  passo 3
  diz "Ligando o servidor"
  if ! ryx server always --apply --yes </dev/null; then
    ! volta_atras || para "a versão nova não ligou o servidor. Voltei para a anterior, que está no ar."
    para "o servidor não ligou; o motivo está acima"
  fi
  religa
  no_ar || ! volta_atras || para "a versão nova não subiu. Voltei para a anterior, que está no ar."
  no_ar || para "o servidor ainda não respondeu. Digite exit, abra o Termux de novo e cole a linha outra vez."
  passo 4
  diz "Pronto. Voltando para o Kraken."
  # O endereço vale uma vez e só neste aparelho: o app já abre dentro do painel
  entrada=$(ryx app open 2>/dev/null | grep -oE 'http://127\.0\.0\.1:8765/\?token=[A-Za-z0-9_-]+' | head -n 1)
  am start -n mesh.kraken.app/.Main --ez preparado true ${entrada:+--es entrada "$entrada"} >/dev/null 2>&1 || diz "Abra o app Kraken."
}

# Tudo em função: se a linha chegar pela metade, nada roda.
principal
