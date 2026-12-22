# Sinai Connect — Light

## Iniciar no Windows

Dê dois cliques em **iniciar.cmd**. O painel abre em [127.0.0.1:8766](http://127.0.0.1:8766). Mantenha a janela de comando aberta. Para encerrar, pressione Ctrl+C nessa janela. A instalação usa Python 3.12 e cria um ambiente virtual em `.venv` se necessário.

Se aparecer **Failed to fetch** ou **Sem resposta do Sinai Connect**, execute **iniciar.cmd** de novo. Volte à aba que já estava preenchida e tente salvar novamente. Se o serviço já estiver ativo, o comando abre o painel sem iniciar outro servidor. Depois da instalação, também é possível executar `sinai/app.py` pelo editor.

### Primeiro uso

1. Abra **Configurar integrações** e informe o App Token e o Access Token da [API Superlógica Condomínios](https://apicondominios.superlogica.com/). Use uma conta com leitura de condomínios e despesas. Informe as chaves apenas no painel local. Clique em **Testar e salvar**. O painel consulta um condomínio ativo e as despesas do dia para esse condomínio. Se o teste falhar, as chaves anteriores são preservadas.
2. Clique em **Sincronizar**. Os meses sugeridos abrangem os dois anteriores ao mês selecionado, o próprio mês e o seguinte. Amplie o início se precisar localizar uma referência paga mais antiga. O intervalo da importação considera o vencimento.
3. Acompanhe a contagem de condomínios. A sincronização consulta a API por condomínio, em sequência. O cancelamento pode aguardar a resposta da requisição atual. Em caso de erro ou cancelamento antes da gravação, o cache anterior é mantido.
4. Escolha o mês de vencimento e clique em **Selecionar sem anexo** para restringir a lista às UCs com pelo menos uma despesa Light explicitamente sem anexo. Clique novamente para desfazer o filtro. Verifique também a tabela de revisão.
5. Em **Cadastrar UC**, escolha um condomínio já importado para vincular o código ao ID correto. Também é possível criar uma entrada local independente. Preserve zeros iniciais. Cadastros locais não são mesclados por nome ou CNPJ. A mesma UC em condomínios ativos diferentes recebe um aviso de revisão.

**Desconectar** remove os tokens salvos. Os cadastros e o histórico permanecem no computador. A chave opcional do Gemini pode ser guardada e removida, mas ainda não é usada.

## Buscar e arquivar faturas da Light

Consulte o [mapa dos botões da Light](MAPA.md#mapa-dos-botões-da-light) para acompanhar as telas de segunda via, troca de cliente e download.

Para consultar várias instalações, clique em **Buscar faturas** e marque as UCs na lista, ou marque direto na tabela e clique em **Buscar selecionadas**. Confira a quantidade selecionada, escolha a referência e clique em **Iniciar lote**. A **Fila de capturas** exibe todas as UCs enviadas. O painel usa uma aba do Edge e inicia a próxima UC depois de registrar o resultado da anterior. Use **Mostrar Edge** se o portal pedir intervenção.

1. Sincronize as instalações do Superlógica ou cadastre uma UC. Clique em **Buscar fatura** na linha desejada e confira a referência.
2. Em **Escolher automaticamente**, o painel tenta a segunda via com os dados do cadastro e reaproveita uma sessão autenticada quando disponível. Se uma tentativa falhar, tenta o próximo acesso disponível na mesma aba. Na área logada, o Sinai procura o condomínio em **Clientes vinculados** e só troca para um vínculo que consegue identificar. Se a Light pedir login, CAPTCHA ou seleção inicial, use o Edge para continuar.
3. Quando a Light mostra a UC e uma única fatura na referência solicitada, o Sinai aciona **Baixar**. O PDF passa pela conferência de emissor, UC e referência e fica em `Faturas`, na pasta do condomínio, com referência, vencimento e UC no nome. Se o portal só exibir o PDF no visualizador, salve o original e use **Validar e arquivar PDF**.
4. Quando a UC confere e o portal mostra **Em Aberto (0)** junto da mensagem de contas em dia, sem filtro de período, o Sinai grava só o TXT **EM DIA** na pasta do condomínio. A ausência da referência solicitada com outras faturas em aberto, ou uma tela inconclusiva, fica registrada para revisão no painel.

O Edge usa um perfil da Light em `dados/edge-light` para capturas individuais. O lote usa um perfil temporário compartilhado entre suas UCs. Ao retornar da segunda via, o Sinai tenta o botão **Voltar** da Light. Quando esse botão não reabre o formulário, navega para ele na mesma aba. O login e eventuais desafios podem exigir intervenção no portal.

Em **Buscar uma fatura → Login da Light para este condomínio**, você pode salvar o usuário e a senha usados na Light. O cofre usa a proteção DPAPI da conta atual do Windows. Ao abrir a tela oficial de login, o Sinai preenche os campos configurados e clica em **Entrar**. Se a Light listar empresas no início, o Sinai tenta selecionar o condomínio pelo CNPJ. Um CAPTCHA ou uma lista sem correspondência única requer intervenção no Edge. O mesmo acesso é usado pelas UCs vinculadas ao condomínio.

Para acompanhar uma troca de cliente manualmente, execute `.venv\Scripts\python.exe -m sinai.mapear_light`. O diagnóstico abre um perfil temporário do Edge e guarda apenas os controles reconhecidos e os caminhos das páginas em `dados/mapa-light-*.log`.

## Sincronização cadastral

- Servidor FastAPI local, SQLite em WAL e painel inicial. A sincronização é iniciada pelo operador. O sistema percorre automaticamente as páginas de condomínios ativos e de despesas do intervalo, inclusive após páginas curtas. Não há agendamento diário nem alterações no Superlógica.
- Consultas GET em `condominios/get` e `despesas/index`. As datas da API seguem MM/DD/AAAA. O sistema procura a Light pelo nome ou CNPJ e códigos com identificação de UC, instalação ou código de cliente em campos e textos de cadastro ou despesa. Preserva pontuação no original e zeros na chave numérica. Não presume equivalência entre códigos de comprimentos distintos.
- A lista mostra a próxima competência após a maior competência paga disponível no cache por UC. Na ausência dela usa o mês anterior, o atual e o seguinte à data do computador. O seletor de vencimento serve para o filtro de anexos e diagnósticos. Não altera a referência alvo.
- Os nomes de campos de despesa precisam ser conferidos no primeiro uso real. O leitor aceita, entre outros, `dt_vencimento_pdes`, `fl_liquidado_pdes`, `dt_liquidacao_pdes`, `dt_competencia_des`, `arquivos`, `anexos` e referências como `REF 11/2026` no complemento. Um anexo ausente da resposta ou nulo fica desconhecido. O código não transforma a data de vencimento em competência nem associa despesas ambíguas à única instalação cadastrada.
- A coluna de consulta informa as referências com anexo confirmado ou PDF local com SHA-256 conferido. Consulte [MAPA.md](MAPA.md) para os detalhes do portal e as etapas de automação em lote.

## Dados e testes

O banco fica em `dados/sinai_light.sqlite3`. Os tokens e a chave opcional usam DPAPI do usuário atual do Windows. Os dados cadastrais e metadados das despesas ficam em SQLite sem criptografia adicional. Preserve a privacidade da pasta do projeto e não compartilhe o banco, faturas ou gravações originais. Feche o servidor antes de copiar a pasta de dados para backup.

Para executar os testes na pasta do projeto, use `.venv\Scripts\python.exe -m unittest discover -v`. A suíte usa bancos temporários, DPAPI real no Windows e respostas simuladas do Superlógica. Não precisa de credenciais.
