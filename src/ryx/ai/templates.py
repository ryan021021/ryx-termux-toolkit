"""Modelos prontos de agente e as ferramentas de IA que a tela sugere."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Template:
    group: str
    name: str
    about: str
    task: str
    sources: tuple[str, ...] = ()
    needs: str = ""  # fonte que a pessoa completa: "pagina", "arquivo", "registro" ou "agente"
    every: int = 1440
    at: str = ""
    event: str = ""


TEMPLATES: dict[str, Template] = {
    "vigia": Template(
        "Servidor", "Vigia do servidor",
        "Lê bateria, memória, disco e serviços e diz se algo precisa de você.",
        "Olhe os dados do aparelho. Se estiver tudo certo, diga só isso em uma linha. "
        "Se algo precisar de atenção, diga o que é, por que importa e o que fazer primeiro.",
        ("aparelho",), every=360),
    "resumo": Template(
        "Servidor", "Resumo do dia",
        "Conta como o servidor está, em linguagem simples.",
        "Escreva um resumo curto do estado do servidor agora: o que está no ar, o que está "
        "parado, como estão bateria, memória e disco, e as tarefas da fila.",
        ("aparelho",), at="08:00"),
    "medico": Template(
        "Servidor", "Médico de serviços",
        "Acorda quando um serviço cai, lê o registro dele e explica o motivo.",
        "Um serviço deste servidor teve problema. Pelo registro, diga em linguagem simples o que "
        "aconteceu, a causa mais provável e o primeiro passo para resolver.",
        ("aparelho",), needs="registro", every=60, event="servico"),
    "guarda": Template(
        "Servidor", "Guarda das entradas",
        "Lê o registro do SSH e avisa de tentativa de entrada estranha.",
        "Leia o registro de acesso. Diga quantas entradas deram certo, quantas falharam e de quais "
        "endereços. Se houver sinal de ataque ou de acesso desconhecido, comece por ele.",
        needs="registro", at="21:00"),
    "bateria": Template(
        "Servidor", "Cuidador da bateria",
        "Acorda com bateria baixa e sugere o que desligar.",
        "A bateria está baixa. Pelos dados, diga quais serviços ou tarefas pesam mais e o que "
        "desligar primeiro para o servidor durar até voltar à tomada.",
        ("aparelho",), every=180, event="bateria"),
    "noticias": Template(
        "Internet", "Jornal particular",
        "Lê um site ou feed e entrega só o que importa.",
        "Escolha as 5 notícias mais importantes do texto. Para cada uma, uma linha com o fato e "
        "outra com por que importa. Não invente nada que não esteja no texto.",
        needs="pagina", at="07:00"),
    "pagina": Template(
        "Internet", "Vigia de página",
        "Compara com a última visita e diz o que mudou.",
        "Compare o texto da página com as suas respostas anteriores, que estão em DADOS. Diga só o "
        "que mudou de importante. Se nada mudou, responda: nada de novo.",
        ("memoria",), needs="pagina", every=360),
    "preco": Template(
        "Internet", "Caçador de preço",
        "Lê a página de um produto e avisa quando o preço muda.",
        "Ache o nome e o preço do produto no texto da página. Compare com o preço das suas "
        "respostas anteriores. Comece pelo preço de agora e diga se subiu, caiu ou ficou igual.",
        ("memoria",), needs="pagina", every=720),
    "leitor": Template(
        "Trabalho", "Leitor de arquivo",
        "Resume um texto que você deixa na pasta dos agentes.",
        "Resuma o arquivo em até 8 linhas: a ideia central, os pontos que decidem algo e o que "
        "ficou em aberto.",
        needs="arquivo"),
    "planejador": Template(
        "Trabalho", "Planejador do dia",
        "Lê a sua lista e monta a ordem do dia.",
        "Leia a lista de afazeres do arquivo. Monte o plano de hoje com no máximo 5 itens, na "
        "ordem, com o motivo da ordem em poucas palavras. O resto fica para depois.",
        needs="arquivo", at="07:30"),
    "revisor": Template(
        "Trabalho", "Revisor",
        "Pega a resposta de outro agente e melhora: um time de dois.",
        "Revise o texto do outro agente: corrija erros, tire o que sobra, aponte o que parece "
        "inventado e devolva a versão final.",
        needs="agente"),
    "posts": Template(
        "Criação", "Ideias de post",
        "Três ideias prontas para redes sociais, sem repetir as antigas.",
        "Crie 3 ideias de post curtas sobre tecnologia e código aberto. Para cada uma: a primeira "
        "frase, o que mostrar e a chamada final. Não repita as suas ideias anteriores.",
        ("memoria",), at="09:00"),
    "ideias": Template(
        "Criação", "Ideias de projeto",
        "Sugere um projeto novo para fazer no servidor.",
        "Sugira um projeto pequeno e útil para fazer num servidor pessoal com Linux: o que é, para "
        "que serve, as ferramentas e o primeiro passo. Não repita as ideias anteriores.",
        ("memoria",)),
    "professor": Template(
        "Estudo", "Professor",
        "Ensina uma coisa nova de Linux ou de programação por dia.",
        "Ensine um comando ou conceito de Linux, Git, Python ou redes, com um exemplo curto que "
        "funcione no terminal. Não repita os assuntos anteriores.",
        ("memoria",), at="12:00"),
    "idioma": Template(
        "Estudo", "Inglês do dia",
        "Uma frase útil, a pronúncia e um exercício.",
        "Ensine uma frase útil em inglês: a frase, a tradução, como se fala em som de português e "
        "um exercício de uma linha. Não repita as anteriores.",
        ("memoria",), at="10:00"),
    "quiz": Template(
        "Estudo", "Quiz do arquivo",
        "Faz perguntas sobre a matéria que você salvou.",
        "Com base só no arquivo, faça 5 perguntas de múltipla escolha com 4 opções. As respostas "
        "vão no fim, numa linha só.",
        needs="arquivo", at="19:00"),
}  # fmt: skip
# (comando, nome, o que é, como instalar, conta)
TOOLS: tuple[tuple[str, str, str, str, str], ...] = (
    ("claude", "Claude Code", "Agente de programação da Anthropic.",
     "npm install -g @anthropic-ai/claude-code", "sua conta Claude"),
    ("codex", "Codex CLI", "Agente de programação da OpenAI.",
     "ryx store install codex --apply --yes", "sua conta OpenAI"),
    ("gemini", "Gemini CLI", "Agente de programação do Google.",
     "ryx store install gemini-cli --apply --yes", "sua conta Google"),
    ("qwen", "Qwen Code", "Agente de programação do Qwen.",
     "ryx store install qwen --apply --yes", "sua conta Qwen, ou a chave de outro provedor"),
    ("copilot", "GitHub Copilot CLI", "Agente de programação do GitHub.",
     "https://docs.github.com/copilot/how-tos/copilot-cli", "sua conta GitHub"),
    ("agy", "Antigravity CLI", "Agente de programação do Google.",
     "https://antigravity.google", "sua conta Google"),
    ("opencode", "OpenCode", "Agente aberto: usa o modelo que você escolher.",
     "ryx store install opencode --apply --yes", "depende do modelo"),
    ("openclaw", "OpenClaw", "Assistente ligado 24 horas, que atende por mensagem.",
     "ryx store install openclaw --apply --yes", "depende do modelo"),
    ("grok", "Grok Build", "Agente da xAI. Pede Linux com glibc: roda dentro do proot-distro.",
     "https://docs.x.ai/build/overview", "sua conta xAI"),
    ("hermes", "Hermes Agent", "Agente aberto da Nous Research.",
     "https://github.com/NousResearch/hermes-agent", "depende do modelo"),
    ("aichat", "AIChat", "Conversa no terminal com muitos provedores.",
     "ryx store install aichat --apply --yes", "depende do modelo"),
    ("ollama", "Ollama", "Modelos rodando no próprio celular.",
     "ryx store install ollama --apply --yes", "sem conta"),
    ("llama-server", "llama-server", "Motor leve do llama.cpp, que o ryx sabe usar.",
     "ryx store install llama-cpp --apply --yes", "sem conta"),
)  # fmt: skip


def tools(which: Callable[[str], str | None]) -> list[dict[str, object]]:
    """Achar o programa não prova que ele funciona nem que a conta está ligada."""
    return [
        {
            "command": command,
            "name": name,
            "about": about,
            "install": install,
            "account": account,
            "found": which(command) is not None,
        }
        for command, name, about, install, account in TOOLS
    ]
