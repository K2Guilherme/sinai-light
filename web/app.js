"use strict";
const el = id => document.getElementById(id);
const agora = new Date();
const mes = d => d.getFullYear() + "-" + String(d.getMonth()+1).padStart(2,"0");
const ref = v => v ? v.split("-").reverse().join("/") : "—";
const limpar = v => v.normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase();
el("mes").value = mes(agora);
let dados, filtro = false;
const selecao = new Set();
let loteAtivo = false;
let enviandoLote = false;
let capturaIndividualAtiva = false;

function atualizarSelecao() {
  const botao = el("buscarLote");
  botao.disabled = !selecao.size || loteAtivo;
  botao.textContent = selecao.size ? "Buscar selecionadas ("+selecao.size+")" : "Buscar faturas selecionadas";
  el("selecionarLote").disabled = loteAtivo;
  el("selecionarLote").textContent = selecao.size ? "Buscar faturas ("+selecao.size+")" : "Buscar faturas";
  atualizarResumoSelecao();
}

function atualizarResumoSelecao() {
  const total = selecao.size;
  el("selecaoLote").textContent = total ? total+(total===1 ? " UC selecionada" : " UCs selecionadas") : "Marque as UCs que deseja consultar.";
  el("bloqueioLote").hidden = !capturaIndividualAtiva;
  el("iniciarLote").disabled = !total || loteAtivo || enviandoLote || capturaIndividualAtiva;
}

function selecionarUC(id, marcada) {
  if (marcada) selecao.add(id);
  else selecao.delete(id);
  const checkboxTabela = el("linhas").querySelector('input[data-instalacao="'+id+'"]');
  if (checkboxTabela) checkboxTabela.checked = marcada;
  atualizarSelecao();
}

function aviso(msg, erro=false) {
  const area = document.querySelector("dialog[open] [role=alert]") || el("aviso");
  area.hidden = !msg;
  area.textContent = msg;
  area.classList.toggle("erro", erro);
}
async function api(rota, method="GET", body) {
  let r;
  try {
    const arquivo = body instanceof Blob;
    r = await fetch("/api/"+rota, {method,headers:{"Content-Type":arquivo ? "application/pdf" : "application/json","X-Sinai":"local"},
      body:arquivo ? body : body ? JSON.stringify(body) : undefined});
  } catch {
    throw Error("Sem resposta do Sinai Connect neste computador. Abra iniciar.cmd na pasta Projeto Light, mantenha a janela aberta e tente novamente nesta aba.");
  }
  if (!r.ok) throw Error((await r.json().catch(()=>({}))).erro || "Falha no serviço local.");
  return r.json();
}
function acao(fn) {
  return async ev => {
    if (ev) ev.preventDefault();
    try { await fn(ev); } catch(e) { aviso(e.message,true); }
  };
}
function linha(tabela, valores, legenda) {
  const tr = el(tabela).insertRow();
  for (const texto of valores) tr.insertCell().textContent = texto;
  const sub = document.createElement("small");
  sub.textContent = legenda;
  tr.cells[0].append(sub);
  return tr;
}
function desenhar() {
  if (!dados) return;
  const termo = limpar(el("busca").value.trim());
  const itens = dados.instalacoes.filter(i => (!filtro || i.sem_anexo) &&
    limpar([i.nome,i.codigo,i.original,i.id_condominio].join(" ")).includes(termo));
  const selecaoEmFoco = el("linhas").contains(document.activeElement)
    ? document.activeElement.dataset.instalacao : undefined;
  el("linhas").replaceChildren();
  for (const i of itens) {
    const status = i.pedir_sindico ? "Pedir ao síndico" :
      i.revisar ? "Revisar código em mais de um condomínio" :
      i.referencias.map(r=>i.pular[r] ? ref(r)+" · "+i.pular[r] : "").filter(Boolean).join("\n") || "A consultar";
    const tr = linha("linhas",[i.nome,i.original,ref(i.ultima_paga),i.referencias.map(ref).join(" · "),status],
      (i.id_condominio.startsWith("local-") ? "Local" : "ID "+i.id_condominio)+" · "+i.origem);
    if (i.pedir_sindico) {
      const b = document.createElement("span");
      b.className = "badge badge-sindico";
      b.textContent = "Pedir ao síndico";
      if (i.observacao_sindico) b.title = i.observacao_sindico;
      tr.cells[0].append(b);
    }
    if (i.cnpj_compartilhado) {
      const b = document.createElement("span");
      b.className = "badge badge-cnpj";
      b.textContent = "CNPJ compartilhado · busca por nome";
      tr.cells[0].append(b);
    }
    const cel = tr.insertCell();
    const buscar = document.createElement("button");
    buscar.textContent = "Consultar esta UC";
    buscar.onclick = acao(()=>selecao.size ? abrirSelecaoLote(i.id) : abrirCaptura(i.id));
    cel.append(buscar);
    if (i.captura === "baixada" || i.captura === "em_dia") {
      const emDia = i.captura === "em_dia";
      const pdf = document.createElement("a");
      pdf.href = "/api/"+(emDia ? "comprovantes/" : "faturas/")+i.id;
      pdf.target = "_blank";
      pdf.rel = "noopener";
      pdf.textContent = (emDia ? "TXT em dia · " : "PDF ")+ref(i.ref_capturada);
      cel.append(" ", pdf);
    }
    const marcar = document.createElement("input");
    marcar.type = "checkbox";
    marcar.checked = selecao.has(i.id);
    marcar.dataset.instalacao = String(i.id);
    marcar.setAttribute("aria-label", "Selecionar "+i.nome+" UC "+i.original);
    marcar.onchange = ()=>selecionarUC(i.id, marcar.checked);
    const celSelecao = tr.insertCell(0);
    celSelecao.className = "colunaSelecao";
    const alvoSelecao = document.createElement("label");
    alvoSelecao.append(marcar);
    celSelecao.append(alvoSelecao);
    if (marcar.dataset.instalacao === selecaoEmFoco) marcar.focus({preventScroll:true});
  }
  el("vazio").hidden = itens.length>0;
  const inicio = !dados.instalacoes.length;
  el("motivo").textContent = inicio ? "Cadastre sua primeira instalação" : "Nenhuma instalação neste filtro";
  el("ajuda").textContent = inicio ? "Importe do Superlógica ou use Cadastrar UC para começar." : "Revise o mês, a busca ou o filtro de anexos.";
  el("comecar").hidden = !inicio || dados.superlogica;
}
async function atualizar() {
  const periodo = el("mes").value;
  if (!periodo) return;
  const retorno = await api("painel?mes="+encodeURIComponent(periodo));
  if (periodo!==el("mes").value) return;
  dados = retorno;
  const existentes = new Set(dados.instalacoes.map(i=>i.id));
  for (const id of selecao) if (!existentes.has(id)) selecao.delete(id);
  atualizarSelecao();
  el("ultima").textContent = !dados.superlogica ? "Superlógica desconectado" :
    dados.sincronizacao ? "Última sincronização em "+dados.sincronizacao : "Tokens salvos. Sincronize para importar os dados.";
  el("cobertura").textContent = dados.atualizado_em ? "Despesas de "+ref(periodo)+" atualizadas em "+dados.atualizado_em :
    "Mês sem sincronização. Importe o período para conferir anexos e pendências.";
  el("condos").textContent = dados.condominios.length;
  el("total").textContent = dados.instalacoes.length;
  el("faltam").textContent = dados.instalacoes.filter(i=>i.sem_anexo).length;
  el("pendentes").textContent = dados.diagnosticos.length;
  el("revisao").hidden = !dados.diagnosticos.length;
  el("erros").replaceChildren();
  for (const d of dados.diagnosticos) linha("erros",[d.nome,d.id_despesa,ref(d.vencimento),d.motivo],"ID "+d.id_condominio);
  el("removerSl").hidden = !dados.superlogica;
  el("removerG").hidden = !dados.gemini;
  el("statusSl").textContent = dados.superlogica ? "Tokens salvos neste Windows." : "Use as duas chaves da API de Condomínios.";
  el("statusG").textContent = dados.gemini
    ? "Chave salva neste Windows (Gemini 2.5 Flash ativo)."
    : "Opcional · usado para desambiguar nomes abreviados e destravar popups.";
  desenhar();
}
function abrir(id) {
  const dialog = el(id);
  dialog.querySelector("[role=alert]").textContent="";
  dialog.showModal();
}
for (const dialog of document.querySelectorAll("dialog")) {
  dialog.querySelector(".fechar").onclick = ()=>dialog.close();
  dialog.onclose = ()=> dialog.querySelectorAll("form").forEach(f=>f.reset());
}
async function consultarLightPadrao() {
  el("statusLightPadrao").textContent = "Consultando o cofre…";
  el("removerLightPadrao").hidden = true;
  try {
    const r = await api("light/acesso-padrao");
    el("statusLightPadrao").textContent = r.salvo
      ? "Login padrão salvo neste Windows (usado em todos os condomínios sem login próprio)."
      : "Nenhum login padrão salvo.";
    el("removerLightPadrao").hidden = !r.salvo;
  } catch (erro) {
    el("statusLightPadrao").textContent = erro.message;
  }
}
el("config").onclick = el("comecar").onclick = ()=>{
  abrir("integracoes");
  consultarLightPadrao();
};
el("lightPadrao").onsubmit = acao(async()=>{
  await api("light/acesso-padrao","POST",Object.fromEntries(new FormData(el("lightPadrao"))));
  el("lightPadrao").reset();
  aviso("Login padrão da Light salvo neste Windows.");
  await consultarLightPadrao();
});
el("removerLightPadrao").onclick = acao(async()=>{
  await api("light/acesso-padrao","DELETE");
  el("lightPadrao").reset();
  aviso("Login padrão da Light removido.");
  await consultarLightPadrao();
});
el("nova").onclick = acao(()=>{
  const lista=el("escolha");
  lista.replaceChildren(new Option("Novo condomínio local",""));
  for (const c of dados.condominios) lista.add(new Option(c.nome+" · "+c.id_condominio,c.id_condominio));
  lista.onchange();
  abrir("cadastro");
});
el("escolha").onchange = ()=>{
  el("novo").hidden=!!el("escolha").value;
  el("nome").required=!el("novo").hidden;
  el("novo").querySelectorAll("input").forEach(i=>i.disabled=el("novo").hidden);
};
el("busca").oninput = desenhar;
el("mes").onchange = acao(atualizar);
el("filtro").onclick = ()=>{
  filtro=!filtro;
  el("filtro").setAttribute("aria-pressed",String(filtro));
  desenhar();
};
el("marcarVisiveis").onclick = ()=>{
  const caixas = [...el("linhas").querySelectorAll('input[data-instalacao]')];
  if (!caixas.length) return;
  const marcarTodos = caixas.some(c => !c.checked);
  for (const c of caixas) {
    const id = Number(c.dataset.instalacao);
    c.checked = marcarTodos;
    if (marcarTodos) selecao.add(id);
    else selecao.delete(id);
  }
  atualizarSelecao();
};
el("tokens").onsubmit = acao(async ev=>{
  const form = ev.currentTarget;
  const dialog = el("integracoes");
  const chaves = Object.fromEntries(new FormData(form));
  const botao = el("conectarSl");
  const controles = dialog.querySelectorAll("button,input");
  controles.forEach(c=>c.disabled=true);
  dialog.oncancel = e=>e.preventDefault();
  botao.textContent = "Testando acesso…";
  aviso("");
  try {
    await api("superlogica","POST",chaves);
    dialog.close();
    await atualizar();
    aviso("Conexão com a Superlógica confirmada. Clique em Sincronizar para importar os dados.");
  } finally {
    controles.forEach(c=>c.disabled=false);
    dialog.oncancel = null;
    botao.textContent = "Testar e salvar";
  }
});
for (const [id,rota,msg] of [["manual","instalacoes","Instalação salva."],["gemini","gemini","Chave salva."]]) {
  el(id).onsubmit = acao(async()=>{
    await api(rota,"POST",Object.fromEntries(new FormData(el(id))));
    el(id).closest("dialog").close();
    await atualizar();
    aviso(msg);
  });
}
for (const [id,rota] of [["removerSl","superlogica"],["removerG","gemini"]]) {
  el(id).onclick=acao(async()=>{
    await api(rota,"DELETE");
    el("integracoes").close();
    await atualizar();
    aviso("Chaves removidas deste computador. Cadastros preservados.");
  });
}
el("sync").onclick=acao(()=>{
  if (!dados?.superlogica) return abrir("integracoes");
  const data = new Date(el("mes").value+"-01T12:00:00");
  const campo=el("intervalo").elements;
  campo.inicio.value=mes(new Date(data.getFullYear(),data.getMonth()-2,1));
  campo.fim.value=mes(new Date(data.getFullYear(),data.getMonth()+1,1));
  abrir("periodo");
});
async function acompanhar() {
  const s=await api("sincronizar");
  el("sync").hidden=s.ativo;
  el("cancelar").hidden=!s.ativo;
  aviso(s.mensagem,s.erro);
  if (s.ativo) setTimeout(acao(acompanhar),1200);
  else await atualizar();
}
el("intervalo").onsubmit=acao(async()=>{
  await api("sincronizar","POST",Object.fromEntries(new FormData(el("intervalo"))));
  el("periodo").close();
  await acompanhar();
});
el("cancelar").onclick=acao(async()=>{await api("cancelar","POST");aviso("Cancelando…");});

let timerLote;
let painelLote = "";
const loteForm = el("alvoLote");
function desenharListaLote() {
  const lista = el("listaLote");
  const termo = limpar(el("buscaLote").value.trim());
  const itens = dados.instalacoes.filter(i=>
    limpar([i.nome,i.codigo,i.original,i.id_condominio].join(" ")).includes(termo));
  lista.replaceChildren();
  for (const item of itens) {
    const escolher = document.createElement("label");
    const marcar = document.createElement("input");
    marcar.type = "checkbox";
    marcar.checked = selecao.has(item.id);
    marcar.disabled = enviandoLote;
    marcar.onchange = ()=>selecionarUC(item.id, marcar.checked);
    escolher.append(marcar, item.nome+" · UC "+item.original);
    lista.append(escolher);
  }
  if (!itens.length) {
    const vazio = document.createElement("p");
    vazio.textContent = "Nenhuma UC corresponde à busca.";
    lista.append(vazio);
  }
}
function abrirSelecaoLote(id) {
  if (!dados?.instalacoes.length) throw Error("Sincronize ou cadastre ao menos uma UC para buscar faturas.");
  if (loteAtivo) throw Error("Há consultas em andamento na fila de capturas.");
  if (id) selecionarUC(id, true);
  loteForm.elements.referencia.value = el("mes").value;
  el("buscaLote").value = "";
  desenharListaLote();
  atualizarResumoSelecao();
  abrir("lote");
  acompanharCaptura();
}
el("buscarLote").onclick = el("selecionarLote").onclick = acao(()=>abrirSelecaoLote());
function selecionarSemAnexo() {
  if (!dados?.instalacoes.length) throw Error("Sincronize ou cadastre ao menos uma UC primeiro.");
  const sem = dados.instalacoes.filter(i => i.sem_anexo && !i.pedir_sindico);
  const ignoradosSindico = dados.instalacoes.filter(i => i.sem_anexo && i.pedir_sindico).length;
  if (!sem.length) {
    throw Error(ignoradosSindico
      ? `Há ${ignoradosSindico} UC(s) sem anexo, mas todas têm aviso de "Pedir ao síndico".`
      : "Nenhuma UC sem anexo encontrada neste mês. Clique em 'Consultar sem anexo (API)' ou confira o mês.");
  }
  selecao.clear();
  for (const i of sem) selecao.add(i.id);
  desenhar();
  atualizarSelecao();
  const periodoTxt = ref(el("mes").value);
  aviso(ignoradosSindico
    ? `${sem.length} UC(s) sem anexo selecionada(s) em ${periodoTxt}. ${ignoradosSindico} marcada(s) como "Pedir ao síndico" foram ignoradas.`
    : `${sem.length} UC(s) sem anexo selecionada(s) em ${periodoTxt}.`);
  return sem.length;
}
el("selecionarTodasSemAnexo").onclick = acao(()=>{
  selecionarSemAnexo();
  filtro = true;
  el("filtro").setAttribute("aria-pressed", "true");
  desenhar();
});
el("syncSemAnexo").onclick = acao(async()=>{
  if (!dados?.superlogica) return abrir("integracoes");
  const m = el("mes").value;
  if (!m) throw Error("Escolha o mês de vencimento primeiro.");
  await api("sincronizar", "POST", {inicio: m, fim: m});
  filtro = true;
  el("filtro").setAttribute("aria-pressed", "true");
  aviso("Consultando despesas Light sem anexo no Superlógica para " + ref(m) + "…");
  await acompanhar();
});
el("buscarSemAnexo").onclick = acao(()=>{
  selecionarSemAnexo();
  abrirSelecaoLote();
});
el("loteSemAnexo").onclick = acao(()=>{
  selecionarSemAnexo();
  desenharListaLote();
  atualizarResumoSelecao();
});
el("buscaLote").oninput = desenharListaLote;

async function acompanharLote() {
  clearTimeout(timerLote);
  try {
    const itens = await api("lote");
    const ativos = itens.filter(i=>i.estado==="andamento").length;
    const fila = itens.filter(i=>i.estado==="fila").length;
    const salvas = itens.filter(i=>i.estado==="salva").length;
    const emDia = itens.filter(i=>i.estado==="em_dia").length;
    const mudou = JSON.stringify(itens);
    const atualizouFaturas = painelLote && mudou !== painelLote && salvas + emDia !== (
      JSON.parse(painelLote).filter(i=>i.estado==="salva" || i.estado==="em_dia").length);
    loteAtivo = Boolean(ativos || fila);
    atualizarSelecao();
    el("progressoLote").hidden = !itens.length;
    el("limparFila").hidden = !itens.length || loteAtivo;
    el("resetarCiclo").disabled = loteAtivo || capturaIndividualAtiva;
    if (mudou !== painelLote) {
      painelLote = mudou;
      const revisar = itens.filter(i=>i.estado==="falhou").length;
      el("resumoLote").textContent = salvas+" PDFs · "+emDia+" em dia · "+revisar+" para revisar · "+ativos+" em andamento · "+fila+" na fila";
      el("linhasLote").replaceChildren();
      for (const item of itens) {
        const tr = linha("linhasLote",[item.nome,ref(item.referencia),item.mensagem],"UC "+item.uc);
        const rotas = {segunda_via:"Segunda via", segunda_via_cpf:"Segunda via por CPF", login:"Portal com login"};
        if (item.tentativas?.length) {
          const tentativas = document.createElement("small");
          tentativas.textContent = item.tentativas.map(r=>rotas[r]).filter(Boolean).join(" → ");
          tr.cells[2].append(tentativas);
        }
        const acoes = tr.insertCell();
        const botao = (texto, acaoLote)=>{
          const b = document.createElement("button");
          b.textContent = texto;
          b.onclick = acao(async()=>{
            await api("lote/"+item.id+"/"+acaoLote,"POST");
            await acompanharLote();
          });
          acoes.append(b," ");
        };
        if (item.estado === "andamento") {
          botao("Mostrar Edge","mostrar");
          if (item.outra_entrada) botao("Tentar outro acesso","trocar");
        }
        if (item.estado === "fila" || item.estado === "andamento") botao("Cancelar","cancelar");
        if (item.estado === "salva" || item.estado === "em_dia") {
          const link = document.createElement("a");
          link.href = "/api/"+(item.estado==="em_dia" ? "comprovantes/" : "faturas/")+item.id+"?referencia="+encodeURIComponent(item.referencia);
          link.target = "_blank";
          link.rel = "noopener";
          link.textContent = item.estado==="em_dia" ? "Abrir TXT" : "Abrir PDF";
          acoes.append(link);
        }
      }
    }
    if (atualizouFaturas) await atualizar();
  } finally {
    if (loteAtivo) {
      clearTimeout(timerLote);
      timerLote = setTimeout(acao(acompanharLote), 1400);
    }
  }
}
loteForm.onsubmit = acao(async()=>{
  if (!selecao.size || loteAtivo || enviandoLote || capturaIndividualAtiva) return;
  enviandoLote = true;
  atualizarResumoSelecao();
  const caixas = el("listaLote").querySelectorAll("input[type=checkbox]");
  caixas.forEach(caixa=>caixa.disabled = true);
  try {
    await api("lote","POST",{
      instalacoes:[...selecao],referencia:loteForm.elements.referencia.value,
      entrada:loteForm.elements.entrada.value,headless:Boolean(loteForm.elements.headless?.checked),
      janela_meses:Boolean(loteForm.elements.janela_meses?.checked),
    });
    loteAtivo = true;
    selecao.clear();
    atualizarSelecao();
    el("lote").close();
    desenhar();
    await acompanharLote();
    if (!el("progressoLote").hidden) el("progressoLote").scrollIntoView({block:"start"});
  } finally {
    enviandoLote = false;
    caixas.forEach(caixa=>caixa.disabled = false);
    atualizarResumoSelecao();
  }
});

const alvo = el("alvoFatura").elements;
const formAcessoLight = el("acessoLight");
let verificandoCaptura = false;
let consultaCadastro = 0;
let consultaAcesso = 0;
function statusAcessoLight(salvo) {
  el("statusAcessoLight").textContent = salvo
    ? "Usuário e senha salvos para este condomínio neste Windows."
    : "Cadastre o usuário e a senha usados no portal da Light.";
  el("removerAcessoLight").hidden = !salvo;
}
async function consultarAcessoLight() {
  const consulta = ++consultaAcesso;
  el("removerAcessoLight").hidden = true;
  el("statusAcessoLight").textContent = "Consultando o cofre…";
  try {
    const r = await api("light/acesso/"+alvo.instalacao.value);
    if (consulta === consultaAcesso) statusAcessoLight(r.salvo);
  } catch (erro) {
    if (consulta === consultaAcesso) el("statusAcessoLight").textContent = erro.message;
  }
}
formAcessoLight.onsubmit = acao(async()=>{
  const rota = "light/acesso/"+alvo.instalacao.value;
  const acesso = Object.fromEntries(new FormData(formAcessoLight));
  await api(rota,"POST",acesso);
  formAcessoLight.reset();
  aviso("");
  await consultarAcessoLight();
});
el("removerAcessoLight").onclick = acao(async()=>{
  await api("light/acesso/"+alvo.instalacao.value,"DELETE");
  formAcessoLight.reset();
  aviso("");
  await consultarAcessoLight();
});

async function mostrarDadosFatura() {
  const consulta = ++consultaCadastro;
  const mensagem = el("dadosFatura");
  if (alvo.entrada.value === "login") {
    mensagem.textContent = "O login e a escolha do cliente são feitos no Edge.";
    return;
  }
  mensagem.textContent = "Consultando CPF ou CNPJ e CEP…";
  try {
    const dados = await api("captura/dados/"+alvo.instalacao.value);
    if (consulta !== consultaCadastro) return;
    const completo = dados.campos.includes("CEP") && dados.campos.some(c=>c==="CPF" || c==="CNPJ");
    if (alvo.entrada.value === "automatico" && !completo) {
      mensagem.textContent = "Cadastro sem CPF ou CNPJ e CEP completos. O Sinai começará pelo login.";
    } else {
      mensagem.textContent = dados.campos.length
        ? dados.origem + " · Campos disponíveis: " + dados.campos.join(", ") + ". Confira no Edge."
        : dados.origem + " · Informe CPF ou CNPJ e CEP no portal da Light.";
    }
  } catch (erro) {
    if (consulta === consultaCadastro) mensagem.textContent = erro.message;
  }
}
function selecionarInstalacao() {
  const item = dados.instalacoes.find(i=>String(i.id)===alvo.instalacao.value);
  if (!item) return;
  alvo.referencia.value = (item.referencias.includes(el("mes").value) ? el("mes").value : item.referencias[0]);
  formAcessoLight.reset();
  consultarAcessoLight();
  mostrarDadosFatura();
}
function abrirCaptura(id) {
  if (!dados?.instalacoes.length) throw Error("Importe ou cadastre uma UC para buscar a fatura.");
  alvo.instalacao.replaceChildren(...dados.instalacoes.map(i=>new Option(i.nome+" · UC "+i.original,i.id)));
  if (id) alvo.instalacao.value=String(id);
  selecionarInstalacao();
  abrir("captura");
  acompanharCaptura();
}
alvo.instalacao.onchange = selecionarInstalacao;
alvo.entrada.onchange = mostrarDadosFatura;

function estadoCaptura(ativo, mensagem, outraEntrada=false) {
  capturaIndividualAtiva = ativo;
  atualizarResumoSelecao();
  for (const c of [alvo.instalacao, alvo.referencia, alvo.entrada, alvo.headless, alvo.janela_meses, el("abrirLight"), el("importarFatura"), el("pdfFatura")]) {
    if (c) c.disabled = ativo;
  }
  el("cancelarFatura").hidden = !ativo;
  el("trocarAcesso").hidden = !ativo || !outraEntrada;
  el("resultadoFatura").textContent = mensagem;
}

async function acompanharCaptura() {
  if (verificandoCaptura) return;
  verificandoCaptura = true;
  try {
    const s = await api("captura");
    estadoCaptura(s.ativo, s.mensagem, s.outra_entrada);
    if (s.ativo) setTimeout(acompanharCaptura, 1000);
    else if (s.mensagem && !s.erro) await atualizar();
  } catch(e) {
    aviso(e.message, true);
  } finally {
    verificandoCaptura = false;
  }
}
el("alvoFatura").onsubmit = acao(async()=>{
  await api("captura","POST",{id_instalacao:Number(alvo.instalacao.value),
    referencia:alvo.referencia.value,entrada:alvo.entrada.value,
    headless:Boolean(alvo.headless?.checked),janela_meses:Boolean(alvo.janela_meses?.checked)});
  estadoCaptura(true, "Abrindo o Edge…");
  await acompanharCaptura();
});
document.querySelectorAll("[data-passo-mes]").forEach(btn => {
  btn.onclick = () => {
    const form = btn.dataset.alvo === "lote" ? loteForm : el("alvoFatura");
    const campo = form.elements.referencia;
    if (!campo.value) return;
    const [ano, m] = campo.value.split("-").map(Number);
    const d = new Date(ano, m - 1 + Number(btn.dataset.passoMes), 1);
    campo.value = mes(d);
  };
});
el("cancelarFatura").onclick = acao(async()=>{await api("captura/cancelar","POST");});
el("cancelarIndividualParaLote").onclick = acao(async()=>{
  await api("captura/cancelar","POST");
  await acompanharCaptura();
});
el("trocarAcesso").onclick = acao(async()=>{
  await api("captura/trocar","POST");
  estadoCaptura(true, "Abrindo outro caminho na Light…");
  await acompanharCaptura();
});
el("importarFatura").onclick = acao(async()=>{
  if (!el("alvoFatura").reportValidity()) return;
  const pdf = el("pdfFatura").files[0];
  if (!pdf) throw Error("Selecione primeiro o PDF baixado da Light.");
  el("importarFatura").disabled = true;
  try {
    const r = await api("faturas/"+alvo.instalacao.value+"?referencia="+encodeURIComponent(alvo.referencia.value),"POST",pdf);
    el("pdfFatura").value = "";
    el("resultadoFatura").textContent = "Fatura salva em "+r.arquivo;
    aviso("");
    await atualizar();
  } finally {
    el("importarFatura").disabled = false;
  }
});
el("limparFila").onclick = acao(async()=>{
  await api("lote/limpar","POST");
  painelLote = "";
  el("linhasLote").replaceChildren();
  el("progressoLote").hidden = true;
  aviso("Fila limpa.");
});
el("resetarCiclo").onclick = acao(async()=>{
  const periodo = el("mes").value;
  if (!periodo) throw Error("Escolha o mês antes de resetar o ciclo.");
  if (!confirm("Resetar o painel para " + ref(periodo) + "?\n\nPDFs e comprovantes de outros meses serão movidos para Historico/ (nada é apagado) e a fila/status serão limpos.")) return;
  const r = await api("ciclo/resetar","POST",{mes:periodo});
  selecao.clear();
  painelLote = "";
  el("linhasLote").replaceChildren();
  el("progressoLote").hidden = true;
  await atualizar();
  aviso(`Ciclo resetado para ${ref(periodo)}. ${r.arquivados} arquivo(s) movido(s) para Historico/ e ${r.mantidos} mantido(s) no mês.`);
});
acao(async()=>{await atualizar();await Promise.all([acompanhar(), acompanharLote()]);})();
