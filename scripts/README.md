# Scripts

Para quem mantém o projeto. Quem só usa precisa apenas de `install.sh` e `uninstall.sh`, na raiz.

| Para | Script | O que faz |
|---|---|---|
| **Preparar** | `check-environment.sh` | confere se o ambiente serve; só lê |
| | `instalar-ganchos.sh` | liga a conferência antes de cada commit, neste clone |
| **Conferir** | `lint.sh` | `ruff check` e `ruff format --check` |
| | `verify-install.sh` | confere se a instalação está inteira; só lê |
| | `validate-assets.py` | confere `assets/` contra o manifesto e a paleta |
| **Testar** | `suite.py` | a suíte inteira, em paralelo |
| | `prova.py` | milhares de casos sorteados, com falha provocada |
| | `mutar.py` | estraga a fonte de propósito e vê se os testes percebem |
| | `testar-gancho.sh` | prova que o gancho recusa código com erro |
| | `testar-termux.sh` | a suíte no Termux oficial, com docker |
| | `testar-mesh-termux.sh` | a rede entre dois Termux oficiais, com docker |
| **Testar em aparelho** | `testar-no-aparelho.sh` | teste completo dentro do Termux |
| | `testar-servidor.py` | os serviços, com o runit de verdade |
| | `testar-mesh-em-casa.py` | a rede entre dois aparelhos no mesmo Wi-Fi |
| | `verificar-a15.sh` | três checagens da tabela de compatibilidade |
| **Montar** | `montar_apk.py` | o app do Android, em `dist/` |
| | `montar_pc.py` | o programa do computador, em `dist/` |
| | `telas.py` | as telas do README, com um celular de exemplo |
| **Lançar** | `build-release.py` | o pacote de código, reproduzível, com somas |
| | `generate-release-notes.py` | as notas da versão, tiradas do `CHANGELOG.md` |
