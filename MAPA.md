# Sinai Connect — Light

**Fase 1 · Mapeamento inicial · 14/12/2026**  
Sinai Imobiliária · Windows · Agência Virtual da Light (RJ) e Superlógica

O primeiro teste é acompanhar **uma mesma unidade consumidora (UC)** desde o cadastro ou a despesa no Superlógica até o cartão da Central e o PDF original. Um mesmo acesso pode exibir contas pessoais, outros clientes e várias instalações. Só uma correspondência confirmada permite arquivar a fatura ou declarar a situação daquela UC.

## Mapa dos botões da Light

### Segunda via verificada no portal

| Controle | Onde fica e como identificar | Como confirmar o próximo passo |
|---|---|---|
| **CPF/CNPJ** e **CEP** | Formulário **Informe seus dados**. Campos com sufixos de ID `_wtCPF_CNPJ_Input` e `_wtInputCEP`. | Os dois campos estão editáveis e os dígitos preenchidos conferem com o cadastro. |
| **Prosseguir** | Botão de envio no canto inferior direito do formulário. Nome acessível **Prosseguir**. Na página verificada, o ID termina em `_wtConteudo_wt9`. | Aguardar a área **Faturas** com a UC e o contador **Em Aberto**. A segunda via pode atualizar a tela na mesma URL. |
| **Voltar** | Link com seta acima do título, à esquerda, com sufixo `_wtLinkVoltar_wt29`. O botão **Voltar** ao lado de **Prosseguir** é outro controle, com sufixo `_wtConteudo_wt14`. | Ao terminar uma consulta, usar o link da página de resultado e esperar o reaparecimento do formulário. Confirmado ao consultar duas UCs na mesma aba. |

### Login e Clientes vinculados

| Controle | Onde fica e como identificar | Como confirmar o próximo passo |
|---|---|---|
| **Entrar** | Formulário **Entre na sua conta**. Campos com sufixos `_wtUserNameInput` e `_wtPasswordInput`. O botão de envio verificado termina em `_wtEntrar_wt27`. | Aguardar a janela de empresas vinculadas ou a área autenticada. Se o portal pedir CAPTCHA ou seleção inicial, aguardar o operador. |
| **Clientes vinculados** | Barra laranja do portal, próxima de **Perfil**. Nome acessível registrado na gravação. | A página de vínculos exibe o painel **Para empresa** e o campo **Pesquisar por Nome/CNPJ**. |
| **Pesquisar por Nome/CNPJ** e **Pesquisar** | Ambos ficam no painel **Para empresa**. O campo fica à esquerda. **Pesquisar** é o botão laranja à direita, ao lado de **Limpar**. O sufixo do botão na gravação é `_wtBtnProximaEtapa`. | A lista deve trazer um vínculo único do condomínio. Usar CNPJ quando a linha o exibir. Se a lista mostrar só nomes, conferir pelo nome exato ou por um nome alternativo já validado. |
| **Acessar cliente** | Controle superior à direita da linha do condomínio, acima de **Desvincular cliente**. Nome acessível exato **Acessar cliente**, com vínculo **Ativo**. | Esperar a atualização da seleção. A Light pode permanecer em **Clientes vinculados** mesmo após o clique. |
| **Voltar** | Link com seta acima do título **Clientes vinculados**. Na gravação, o nome acessível inclui `arrow_back` e o ID termina em `_wtLinkVoltar_wt7`. | Aguardar a **Central de Faturas**. Confirmar o cliente no cabeçalho e a UC no campo da Central antes de consultar ou baixar. |

Os controles da área logada foram identificados nas capturas e no [registro sanitizado](LIGHT.sanitizado.json). A sequência de troca foi testada com uma página simulada. A verificação ao vivo ainda precisa acompanhar o mesmo condomínio no resultado da pesquisa, no cabeçalho da Central e no campo de UC. Os nomes podem aparecer abreviados na Light.

### Faturas e resultado da consulta

| Controle ou sinal | Onde conferir | Decisão |
|---|---|---|
| **Buscar por unidade consumidora** | Primeiro campo de **Faturas** ou **Central de Faturas**, com sufixo `_wtmainSearch`. | A UC deve corresponder ao cadastro. Uma divergência exige revisão. |
| **Período mensal** e **Em Aberto (n)** | Filtros ao lado da UC. O período termina em `_wtMonthInput` e o seletor de situação termina em `_wtFilters_wt151` no resultado verificado. | O período precisa estar sem filtro para confirmar que a UC está em dia. |
| **Contas em dia** | Mensagem verde na lista de faturas. | Com a UC confirmada, sem filtro de período e **Em Aberto (0)**, gravar o TXT e avançar para a próxima UC. |
| **Baixar** | Ícone de download à direita do cartão, ao lado de **PIX** e **Cartão**. Usar o controle com sufixo `_wtbtnDown` dentro do cartão da referência desejada. | Clicar uma vez e concluir somente após validar o PDF pela UC, referência e emissor. A lista tem um controle separado **Baixar selecionadas**. |

A ordem da automação é **localizar o controle na região certa → executar a ação → conferir a mudança na tela → registrar o resultado → voltar e avançar**. Nos resultados ambíguos, o painel registra o ponto que exige revisão. Na área de vínculos, os controles **Desvincular cliente** e **Criar novo vínculo** ficam fora do fluxo. Na área de faturas, a automação usa apenas o controle individual de download.

## 1. Plano de conferência

1. Reproduzir manualmente a troca de cliente. Identificar quando o portal realmente atualiza o cliente e a instalação.
2. Comparar a UC do Superlógica, o número da Central e o campo **Número da UC** do PDF da mesma fatura. Conferir pontuação, comprimento e zeros iniciais.
3. Conferir os estados da Central com a lista completa de contas em aberto. Distinguir vencida, a vencer, ausência de débitos, filtro vazio, carregamento e falha.
4. Acompanhar um download e verificar o caminho alternativo de segunda via. Registrar onde cada caminho permite confirmar a UC.
5. Identificar os campos do Superlógica para vínculo, competência paga, vencimento e anexos. Registrar o que permanecer sem confirmação antes de implementar as fases seguintes.

## 2. Fluxo observado nas nove capturas

Os horários identificam os arquivos de 14/12/2026. A gravação analisada em 15/12/2026 complementa as imagens com seletores e eventos. A estabilidade dos seletores e os tempos de espera dependem de teste ao vivo.

| Captura | Evidência | Ponto a conferir |
|---|---|---|
| 15:22:01 | Entrada por usuário e senha e atalho Segunda via/Consulta Débitos | URL confirmada pelo operador. Login e reCAPTCHA manuais. |
| 15:22:31 | Acesso rápido com CPF/CNPJ, CEP e Prosseguir | Quais campos são obrigatórios em cada caso e o que aparece depois. |
| 15:23:22 | Após o login, janela com empresas vinculadas, nome e CNPJ | Seleção de entrada e comportamento quando há um único cliente. |
| 15:28:17 | Central ao fundo e campanha de negociação com X | Fechar somente o aviso reconhecido. Aguardar a Central ficar disponível. |
| 15:28:52 e 15:31:51 | Menu Clientes vinculados | Caminho para trocar de cliente e repetir o processo. |
| 15:29:16 | Busca por Nome/CNPJ, opção Somente Iniciado com, vínculo Ativo e Acessar cliente | Após Pesquisar, usar Acessar cliente. Nunca usar Desvincular cliente ou Criar novo vínculo. |
| 15:29:48 | Link Voltar do próprio portal | Verificar o momento do clique e a troca efetiva do cliente. |
| 15:31:37 | Central em lista, número de 15 dígitos, Período mensal, Em Aberto (1), contrato Ativo e Baixar | Confirmar a qual UC pertence o cartão e como a lista indica o fim dos resultados. |

**Login confirmado pelo operador em 14/12/2026**

<https://agenciavirtual.light.com.br/Portal/Login.aspx>

**Endereço observado para acesso rápido**  
<https://agenciavirtual.light.com.br/AGV_Segunda_Via_VW/AcessoRapidoSegundaVia.aspx>

### Mapeamento pela página no Edge

Para a Light, observar a estrutura da página (DOM) em **DevTools → Elementos** e o resultado visível das interações. As URLs servem para abrir o portal. Este roteiro dispensa capturar ou reproduzir requisições HTTP. A integração com a API do Superlógica é uma etapa separada.

| Etapa | Elemento a inspecionar | Como verificar se a ação terminou |
|---|---|---|
| Entrada manual | Janela de empresas após o login | A lista permite selecionar o condomínio. |
| Abrir Clientes vinculados | Item clicável do menu superior | O campo Pesquisar por Nome/CNPJ está visível e habilitado. |
| Pesquisar | Campo, botão Pesquisar e área dos resultados | A lista terminou de atualizar e identifica o cliente esperado. Se houver ambiguidade, interromper a seleção. |
| Trocar de cliente | Acessar cliente na linha correta e Voltar do portal | A Central mostra o cliente de destino e a UC esperada. A URL isolada não confirma a troca. |
| Ver contas | Seletor de UC, filtro Em Aberto e lista | A UC ativa corresponde ao cadastro e a lista terminou de carregar. Uma lista vazia sem mensagem conclusiva exige revisão. |
| Baixar | Controle Baixar dentro do cartão escolhido | Verificar se abre uma janela, outra aba ou um download e conferir o documento com a UC e a referência do cartão. |

Os nomes acima são pistas visuais. Para cada controle, registrar a tag e os atributos estáveis disponíveis, conferir se o controle é único no contexto e repetir a observação após uma troca de cliente. Se o inspetor destacar apenas o texto ou o ícone, subir até o elemento clicável. Não registrar valores de formulário, dados de sessão ou código de eventos.

### Entrada confirmada pelo operador

1. O operador faz o login manualmente em **Entrar** e resolve o reCAPTCHA quando solicitado. Aguardar a conclusão da autenticação sem repetir o clique. Se surgir novo desafio, aguardar a intervenção do operador.
2. Esperar até que a janela de escolha de condomínio esteja visível e aceite a seleção. Escolher um condomínio inicial para entrar na área autenticada.
3. Aguardar a página desse condomínio carregar. Fechar a campanha pelo X, se aparecer. Só então abrir **Clientes vinculados**.

O operador relatou demora na entrada. A espera termina quando a próxima tela está pronta para interação. Não há duração fixa confirmada para o clique.

### Troca de cliente confirmada pelo Gravador do Edge em 15/12/2026

1. Pesquisar o condomínio de destino por CNPJ ou nome e aguardar o carregamento. A página pode permanecer em **Clientes vinculados**.
2. Na linha correspondente ao cliente, clicar em **Acessar cliente**. Aguardar a atualização e usar **Voltar** do próprio portal. A gravação associa os dois cliques ao mesmo caminho `/Portal/Clientes_Vinculados.aspx`. Aguardar o conteúdo da Central.
3. Conferir o cliente de destino e a UC antes de usar **Baixar**. Se a Central ainda mostrar o cliente anterior, parar a consulta daquela unidade.

### Evidências da gravação

O original tem 23 eventos e contém credenciais legíveis. Não compartilhar nem reproduzir. [LIGHT.sanitizado.json](LIGHT.sanitizado.json) é um recorte de 14 eventos para leitura, sem login, termo pesquisado, coordenadas ou saída. A numeração abaixo começa em 1 no recorte.

| Eventos | Evidência | Critério para a Fase 4 |
|---|---|---|
| 1 | Seleção inicial em `frame: [0]`, seguida de `/Portal/Inicio.aspx` | Localizar o quadro pela lista de empresas. A posição `ctl02` vale apenas para este exemplo. |
| 2–6 | `aria/Clientes vinculados`, `aria/Pesquisar por Nome/CNPJ`, painel Para empresa e `aria/Pesquisar` | Preferir os nomes acessíveis aos IDs longos. Aguardar os resultados da pesquisa atual. |
| 7 | `aria/ACESSAR CLIENTE` e texto ACESSAR CLIENTE. O ID termina em `wtDesvinculaParaVoceBtn5`. | Exigir o nome acessível exato na linha conferida. O ID é ambíguo. Nunca escolher pela posição `ctl00` ou pelo trecho Desvincula. |
| 8 | `aria/arrow_back Voltar` | Usar o controle interno e verificar a troca efetiva. |
| 9–14 | Quatro cliques no mesmo `wtbtnDown > div > span` e uma tecla Escape após o primeiro. Um evento de navegação não informa URL. | Procurar o botão com sufixo `_wtbtnDown` dentro do cartão validado. Testar um clique, observar download, aba ou janela e conferir o PDF antes de considerar uma nova tentativa. |

A saída **Sair** aparece no fim do original. O fluxo em lote deve manter a sessão entre consultas. O registro não comprova download concluído, duração das esperas, mensagem de ausência de débitos nem vínculo entre os códigos do portal e do PDF.

**Cartão observado.** Na captura das 15:31:37, a referência é Nov/2026, o vencimento é 15/12/2026, o total é R$ 643,94 e a situação é A vencer. “Ativo” qualifica o contrato. “Em Aberto (1)” indica a quantidade no filtro. Nenhum dos três PDFs tem essa combinação de data e valor. O cartão serve de exemplo independente.

**Segunda via.** A captura termina no formulário inicial. Confirmar se o resultado permite escolher a UC e se oferece a mesma fatura original. Uma tela com dados pessoais mascarados pode ocorrer. O vínculo desse formato com o acesso rápido ainda é uma hipótese. O acesso continua manual quando houver autenticação ou desafio.

## 3. Evidência dos PDFs originais

Inspeção visual e leitura da camada de texto local com PDFium e pypdf. Os três exemplos têm uma página. Os finais abaixo servem apenas para reconhecer a amostra. A futura validação exigirá a UC completa.

| Arquivo | Número da UC | Referência | Vencimento | Total | Observação |
|---|---|---|---|---|---|
| EDIFICIO DAS ACACIAS NOV.pdf | 12 dígitos · final 5971 | NOV/2026 | 25/11/2026 | R$ 2.072,23 | Administração condominial |
| EDIFICIO VOLTA DEZ REF NOV.pdf | 11 dígitos · final 5900 | NOV/2026 | 07/12/2026 | R$ 126,06 | Administração condominial |
| MARIA DE LOURDES I VENC DEZ REF NOV.pdf | 12 dígitos · final 5986 | NOV/2026 | 10/12/2026 | R$ 51,25 | Residencial, titular e endereço mascarados. Confirmar vínculo. |

- **Identidade.** O número aparece no quadro verde **Número da UC**, perto das datas de leitura, e no canhoto. O medidor, a referência bancária, a nota fiscal e o código de barras são campos distintos. O nome do arquivo ou o titular, isoladamente, não autorizam o vínculo.
- **Concessionária.** A marca Light e o rótulo da UC aparecem visualmente, mas as buscas literais por eles falharam na camada de texto examinada. Nas três amostras, o CNPJ da Light impresso no cabeçalho (60.444.437/0001-46) coincide com os dígitos 7 a 20 da chave de acesso de 44 dígitos. Na Fase 3, testar com PyMuPDF a validação da chave e do emitente, distinguindo-o do CNPJ do consumidor. Documento inconclusivo exige revisão.
- **Datas e valores.** Ler o quadro **Ref. mês/ano**, **Vencimento** e **Total a pagar**. Distinguir o histórico de consumo e as datas de leitura, emissão e autorização. O canhoto pode concatenar a data com a UC na extração. Duas contas de novembro vencem em dezembro. O PDF sozinho não comprova que uma conta continua em aberto.
- **Comparação.** Guardar identificadores como texto, com o original. Remover apenas a pontuação de apresentação para comparar. A hipótese de preenchimento com zeros até 15 posições depende de um par confirmado. Não truncar códigos, comparar só o final ou presumir que código do cliente e UC sejam iguais.

## 4. Regras para validar no mapeamento

| Condição | Resultado esperado |
|---|---|
| Próxima competência conhecida | Buscar a referência seguinte à última paga da mesma UC no Superlógica, inclusive na virada do ano. |
| Referência paga desconhecida | Usar mês anterior, atual e próximo. Em dezembro de 2026, a janela vai de novembro de 2026 a janeiro de 2027. |
| Selecionar sem anexo | Filtrar despesas Light pelo **mês do vencimento** e pela ausência de anexo. Não deduzir a referência pela data de pagamento. |
| Despesa já anexada ou PDF local validado para a mesma UC e período | Pular a consulta correspondente, registrar o motivo e preservar alertas existentes. Isso não comprova quitação. |
| Conta em aberto e vencida | Exibir referência, vencimento e valor de cada atraso identificado, inclusive fora da janela de download. Uma vencida impede “Em dia” para o condomínio. |
| Apenas contas a vencer | Mostrar em aberto e baixar as elegíveis. Não gerar TXT de quitação. |
| Nenhuma conta em aberto | Exigir UC identificada, consulta concluída e ausência confirmada de débitos, sem filtro que oculte atrasos. Gerar TXT por UC. Só consolidar “Em dia” se todas as UCs do condomínio estiverem confirmadas. |
| Tela carregando, sessão expirada, resultado incompleto, cliente ambíguo, UC divergente ou PDF inconsistente | Registrar a causa, solicitar revisão e impedir arquivamento indevido ou falso “Em dia”. |

**Arquivos previstos por condomínio**

- `CONDOMÍNIO - REF MM-AAAA - VENC DD-MM-AAAA - INSTALAÇÃO.pdf` para o original validado.
- `CONDOMÍNIO - MM-AAAA - INSTALAÇÃO - EM DIA.txt` para o registro local de consulta sem débitos. Definir o mês usado no TXT e no reset para contas com referência e vencimento em meses diferentes.
- `Historico/AAAA-MM/` para os ciclos anteriores. Preservar o cadastro, os registros do mês novo e o histórico com SHA-256.

## 5. Conferência do material recebido e validações futuras

As nove capturas, o relato e os três PDFs foram conferidos. Não há pedido de reenvio. As verificações abaixo podem ser feitas durante os testes das respectivas fases.

### Já documentado

- [x] URL de login, espera pelo reCAPTCHA e escolha do condomínio inicial.
- [x] Campanha, acesso a **Clientes vinculados**, pesquisa por nome ou CNPJ e retorno pelo **Voltar** do portal.
- [x] A lista das 15:29:16 inclui **CD ED AZTECA**. A Central das 15:31:37 exibe esse mesmo cliente, uma conta a vencer e o controle **Baixar**. As imagens mostram o destino da troca, mas não registram cada clique intermediário.
- [x] Formulário de segunda via e campos principais dos três PDFs.

### Verificar durante os testes

- [ ] Comparar uma mesma UC no Superlógica, na Central e no PDF original. Conferir os zeros iniciais e como selecionar uma entre várias instalações.
- [x] Confirmada a ordem **Pesquisar → Acessar cliente → Voltar → Baixar** na gravação.
- [ ] Observar o fim do carregamento após **Pesquisar**, a atualização após **Voltar** e se **Baixar** salva o arquivo ou abre outra tela.
- [ ] Registrar o texto de uma conta vencida e o de ausência de débitos quando esses casos aparecerem. Diferenciar uma lista vazia por filtro de uma consulta completa sem pendências.
- [ ] Conferir o resultado de **Prosseguir** na segunda via e os casos em que se usa cada forma de acesso.
- [ ] Observar paginação, avisos, erro de vínculo e sessão expirada quando ocorrerem.

### Superlógica · Exemplos para a Fase 2

- [ ] Um cadastro e despesas Light paga com anexo e sem anexo. Mostrar, se disponíveis, ID do condomínio, fornecedor, descrição, campo da UC, competência, vencimento, situação, data de pagamento e indicação do anexo. Pode ser captura ou trecho de resposta anonimizado com os nomes originais dos campos.
- [ ] Se houver, uma despesa sem código, um condomínio com várias UCs e a indicação de onde fica o CEP usado na segunda via. Identificar condomínios pelo ID, preservando cadastros com nome ou CNPJ repetido.
- [ ] Confirmar se a amostra residencial de titular mascarado está vinculada ao condomínio indicado no nome do arquivo. Até lá, mantê-la como caso de revisão.

### DevTools opcional no Edge

Depois de concluir o login, pressionar **F12 → Elementos → Ctrl+Shift+C** e selecionar o controle em questão. Enviar um recorte do elemento com a tag, texto visível e atributos estáveis, como `id`, `name`, `role` ou `aria-label`. Priorizar **Acessar cliente**, **Voltar**, seletor de UC, **Baixar** e mensagem sem débitos. Para carregamento, basta descrever o que aparece e o que desaparece.

Ocultar dados pessoais, endereços, protocolos, códigos de pagamento e outros clientes. Não enviar senhas, cookies, tokens, HAR, cabeçalhos de rede, HTML completo ou valores de campos ocultos. Não é preciso executar comandos no Console.

## 6. Próximas fases

- **Fase 2.** Python, FastAPI, SQLite em WAL em `dados/sinai_light.sqlite3`, cadastro manual, vínculos, DPAPI CurrentUser e Superlógica. Testar paginação até o fim mesmo com páginas curtas, duplicidades e despesas sem UC.
- **Fase 3.** Validar a leitura com PyMuPDF e os cartões reais, testar divergências, duplicidade, nomes de arquivo e reset do ciclo.
- **Fase 4.** Sessão persistente do Edge com Playwright, controles do portal, painel local com CSP, lotes de até 500, cancelamento, registro de etapas e uma nova tentativa em falha transitória. Gemini opcional apenas em travamento fora do login, sem decidir sozinho a quitação. Validar o fluxo completo com uma UC antes de testar lotes.

## 7. Implementação local em 15/12/2026

A [Fase 2](README.md) já conta com servidor local, cadastro, SQLite, DPAPI e consulta ao Superlógica. Os testes usam respostas simuladas da API. A primeira sincronização com a conta da Sinai deve conferir os campos da UC, competência, pagamento e anexos. A automação do portal e o envio de imagens ao Gemini continuam fora desta fase.
