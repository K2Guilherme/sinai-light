# Protótipo Light — v0.1 (Windows)

O objetivo é baixar faturas autorizadas sem movimentar mouse/teclado do usuário.
O Edge é iniciado pelo Playwright em um processo independente e, na execução,
é invisível por padrão. A primeira calibração usa uma janela visível.

## O que aproveitamos da captura de 16/12/2026

- 663 requisições: 642 GET e 21 POST.
- Login: POST /portal/Login.aspx; clientes vinculados: GET/POST /portal/Clientes_Vinculados.aspx.
- POST /portal/Inicio.aspx respondeu 200, application/pdf e attachment (ID 549).
- Outra resposta PDF veio de uma rota anonimizada (ID 88).
- A captura não continha os valores, nomes dos campos POST ou seletores HTML
  necessários. Por isso o navegador envia os formulários reais e conserva
  automaticamente o estado Web Forms, sem reproduzir requisições inventadas.
- Não é possível recuperar a URL pública anonimizada do arquivo original.

## Instalação

Extraia o ZIP em uma pasta própria. Abra o PowerShell **nessa pasta**:

    py -m pip install -r requisitos.txt
    py light.py teste

É necessário Microsoft Edge instalado e Python 3.10+. Não use o perfil pessoal
do Edge. Nenhum serviço externo de IA é necessário. Não há credenciais de exemplo reais.

## Calibração inicial (uma vez por fluxo)

    py light.py calibrar publica

Na janela Edge que se abrir, navegue manualmente até a tela de segunda via
CPF/CNPJ + CEP. Volte ao terminal e pressione Enter. A tela inicial deve ter URL
HTTPS estática do domínio agenciavirtual.light.com.br sem query ou fragmento.

Para cada ação do fluxo, informe o número no terminal. Em seguida, mantenha ALT
pressionado e clique no elemento na janela da Light: o script registra apenas
o seletor estrutural do elemento (não o valor do campo). Após capturar o seletor,
realize manualmente a ação normal, sem ALT, quando solicitado, para avançar.
Por exemplo (adapte à tela real, não pressupõe que todos os elementos existam):

1. Ação 1 = preencher; ALT+clique no campo CPF/CNPJ, escolha variável documento.
2. Ação 1 = preencher; campo CEP, variável cep.
3. Se houver seletor de tipo de documento, ação 3 = selecionar lista,
   variável tipo_documento (espera rótulos exatos CPF ou CNPJ); se não houver,
   ignore essa ação.
4. Ação 2 = clicar; botão Consultar. Clique normalmente depois de capturar.
5. Se for preciso escolher UC em uma tabela, ação 4 = clicar linha, com ALT+clique
   no botão da linha e escolha por uc. O executor localizará uma única linha
   correspondente à UC do CSV, não repetirá a posição da primeira linha.
6. Se a lista de faturas mostrar a UC e a referência na mesma linha, ação 6 =
   baixar em linha, escolha ambos. Se mostrar só a referência após selecionar
   a UC, escolha referencia. Se a tela exigir um botão de download separado,
   calibre a seleção da linha antes, depois ação 5 = baixar.
7. Ao capturar o botão de download, o fluxo é salvo e a calibração termina.

Se a página tiver navegação explícita por URL (por exemplo, Clientes Vinculados),
a ação 7 registra a URL estática para que o executor a acesse.
A ação 8 espera um elemento que sinalize a conclusão da etapa anterior.
O modo de captura de linhas funciona com tabelas HTML <tr>; outros formatos
exigem ajustar seletores técnicos em configuracao.json ou adaptar o executor.
Seletores por posição podem ser frágeis a alterações do site; prefira IDs.
Se a janela abrir um popup ou iframe real, esse caso precisa de ajuste adicional.

Depois, calibre o caminho alternativo:

    py light.py calibrar vinculados

Comece na tela de login. Use ação 1 para capturar os campos login e senha
(variáveis login e senha) e ação 2 para o botão de login. Preencha e autentique
manualmente para avançar a calibração, sem compartilhar valores. Depois
acesse Clientes Vinculados, escolha a linha da UC, consulte a referência e
capture o download como no fluxo público. Ao finalizar, configuracao.json
terá apenas URLs estáticas, seletores e nomes de variáveis. Revise-o antes de
compartilhar, porque IDs HTML dinâmicos podem conter dados.

Não envie senhas, CSV real, PDFs ou cookies para outra pessoa. A senha para
execução é solicitada em terminal com getpass, apenas se o caminho autenticado
for necessário; não é armazenada em arquivo.

## Dados de entrada do Superlógica

Nesta versão, o adaptador usa CSV exportado/preparado a partir dos dados
disponíveis no Superlógica. Não inventamos endpoints nem solicitamos token.
A ligação à API de leitura será implementada após identificar a estrutura
real dos dados e permissões do usuário. Nenhum lançamento é alterado.

Copie condominios_exemplo.csv para condominios.csv e substitua os dados
fictícios por dados autorizados. Uma linha por condomínio + UC + competência.
CSV UTF-8 separado por ponto e vírgula; preserve zeros à esquerda.

| Coluna | Uso |
|---|---|
| id_condominio | Identificador local do condomínio |
| uc | Unidade consumidora exata, não código do cliente |
| documento | CPF ou CNPJ do titular utilizado na segunda via |
| cep | CEP de consulta, com oito dígitos |
| ultima_ref_paga | Última competência paga, MM/AAAA; não data de pagamento |
| referencia_alvo | Preferencial: competência pendente já verificada no histórico |
| regra | normal, vinculados, somente_vinculados, sindico |
| ja_anexada | sim ou nao, conforme conferência do Superlógica |

Se referencia_alvo estiver vazia, o script infere a próxima competência após a
última paga. Isso não comprova que não existem atrasos anteriores; forneça
referencias explícitas para cada pendência e marque anexos existentes.
Se a regra for sindico, não consulta a Light: gera pendência para solicitação
humana. Não envia mensagens automaticamente.

## Executar uma unidade

    py light.py executar --csv condominios.csv --limite 1

Se precisar observar uma falha, use:

    py light.py executar --csv condominios.csv --limite 1 --visivel

Depois de validar uma unidade e as duas rotas:

    py light.py executar --csv condominios.csv --limite 0

O modo padrão usa Edge invisível. Não move mouse ou teclado nem controla o
navegador que você usa no dia a dia. A cada tentativa o script cria um contexto
novo e o fecha ao terminar, isolando cookies/sessão em vez de clicar em Sair.
A rota autenticada inicia nova sessão e executa login quando calibrada.
Se disponível, um PDF validado já baixado não é baixado novamente.

## Resultado

- faturas/: os PDFs que passaram na validação (nomes por chave local + referência).
- relatorio.csv: resultados por condomínio, estratégia e competência; preserva histórico.
- Um PDF só é aprovado quando é legível e contém a UC e referência próximas dos
  respectivos rótulos. Datas de vencimento não contam como referência. O arquivo
  temporário inválido é descartado. PDFs digitalizados, layouts diferentes ou
  sem rótulos claros ficam pendentes; não há OCR nesta versão.
- Se a consulta pública falhar, tenta clientes vinculados, exceto se houver
  desafio humano ou domínio externo. CAPTCHA não é resolvido nem contornado.
  Nesse caso interrompe as tentativas dessa unidade e registra pendência.
- Falhas são registradas sem URL completa, senhas, cookies ou payload.
- Nenhum documento é enviado diretamente ao Superlógica.

## Testes e limites

Autotestes de decisão, virada de competência, validação textual e domínio:
    py light.py teste
Teste offline (usa mocks do navegador e PDF real fictício):
    py -m pip install reportlab
    py teste_offline.py
Teste de ponta a ponta com navegador e site HTTP simulado:
    py teste_integracao.py
O último exige Edge funcional; não faz chamadas ao portal da Light.
O ambiente de criação não tinha binário Chromium funcional, portanto esse teste
não pôde ser concluído. Os dois primeiros passaram. A navegação real da Light,
os seletores e o formato de PDF ainda precisam de validação com dados reais
autorizados. O protótipo não deve ser tratado como produção até isso ocorrer.
