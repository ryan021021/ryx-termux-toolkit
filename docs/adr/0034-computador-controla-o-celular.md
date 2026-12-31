# ADR-0034: O computador controla o celular

Estado: ACEITA (31/12/2026). Completa as ADR-0004, 0012, 0019, 0027 e 0033.

## Problema

O painel só abria no próprio celular. Quem está no computador precisava de terminal e túnel feito à mão. O computador não deve
virar servidor nem ser necessário: ele só acessa e controla.

## Decisão

**Conectar.** O computador mostra um QR code com o mesmo código da ADR-0033 (endereço, porta e segredo de 64 bits). O celular lê, abre
aquela porta por 5 minutos na rede dele, e o computador o procura nos 254 endereços da própria rede. Quem atende sem saber o segredo é
ignorado. A pessoa aprova na tela do celular, e ali escolhe se já deixa abrir o painel. Assim o computador nunca abre porta, e o
firewall dele não muda. Sem câmera, o mesmo código se digita.

O app pede a câmera só nessa hora, e a entrega só à página do painel, nunca com áudio. A imagem é lida no aparelho e não sai dele.

**Abrir o painel.** Permissão nova por aparelho, `painel`, desligada de fábrica. Com ela:

- a linha do par no `authorized_keys` passa de `restrict,command=` para `restrict,port-forwarding,permitopen="127.0.0.1:PORTA",
  permitlisten="127.0.0.1:1",command=`: só a porta do painel, nenhum terminal, e nada escuta no celular;
- a mensagem `panel` devolve um convite de 1 minuto e um uso, preso à porta que o computador vai usar;
- o convite vira uma sessão de até 12 horas, separada da sessão do celular. No disco fica só o SHA-256;
- o painel aceita o endereço dessa porta só enquanto há convite ou sessão para ela. `Host`, `Origin`, cookie e CSRF continuam valendo;
- a permissão é relida **a cada pedido**: tirar derruba na hora, até com o túnel aberto.

**Limites de quem vem de fora.** Convidar, aprovar, dar ou tirar permissão e apagar sessões só na tela do celular. Isso evita engano,
não contém quem já manda: o painel instala programas, então a permissão equivale a entregar o celular desbloqueado, e a tela diz isso.

**A rede inteira.** O computador pede ao celular A os outros (`others`); A o apresenta a cada par (`introduce`), com o cartão tirado do
registro de A. O celular B só aceita se a pessoa deu a A, na tela de B, a permissão `apresentar`. O computador entra em B já com
`painel`. Fica anotado quem trouxe: tirar A de B tira também quem A trouxe. O que a pessoa já recusou em B não volta por aqui.

**No computador** há uma janela (tkinter, da biblioteca padrão) num arquivo só. O painel abre no Edge, Chrome, Brave ou Chromium em
janela própria, com perfil só dele.

No Windows há também um instalador, `pc/Kraken.cs`, compilado pelo `csc.exe` do próprio Windows: nenhuma ferramenta ou dependência nova.
É um executável só, que instala, abre e desinstala, para o usuário atual. Usa o Python que a pessoa já tem, e o procura só no `PATH`, na
pasta do Windows e no registro, nunca ao lado do instalador. A chave e a lista ficam em `~/.kraken-mesh`, longe de um `ryx` instalado.

## Por que não

- **Painel na rede com HTTPS:** pediria certificado aceito pelo navegador e abriria mais uma porta no celular.
- **O computador esperar o celular:** o Windows pediria liberação no firewall, e em rede pública bloquearia.
- **Um servidor no computador:** quem usa pediu o contrário, e seria mais uma coisa para proteger.

## Limites

- O instalador não tem assinatura digital: o Windows pode avisar que não conhece o autor. Assinar pede um certificado pago ou de terceiros.
- Os dois precisam estar na mesma rede, sem isolamento entre aparelhos. A procura cobre só a faixa /24 do computador.
- Ler o QR depende do leitor do navegador do Android. Sem ele, digita-se o código.
- O endereço de entrada passa pela linha de comando do navegador, no computador; vale uma vez e por um minuto.
- Se o túnel cair, outro programa do mesmo computador poderia ocupar a porta e receber o cookie. Quem roda programa ali já lê a chave.
