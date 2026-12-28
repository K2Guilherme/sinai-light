"""Recebe downloads feitos pelo operador em um perfil dedicado do Edge."""
from pathlib import Path
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass
import re
from time import monotonic
from urllib.parse import urlparse, urlsplit

from .faturas import MAX_PDF, MESES, ler_pdf
from .ia import (
    analisar_bloqueio_tela,
    desambiguar_cliente,
    inspecionar_tela_visual,
    interpretar_tela_portal,
)
from .superlogica import Falha, mes as deslocar_mes, normalizar

HOST = "agenciavirtual.light.com.br"
URLS = {
    "login": f"https://{HOST}/Portal/Login.aspx",
    "segunda_via": f"https://{HOST}/AGV_Segunda_Via_VW/AcessoRapidoSegundaVia.aspx",
}
ESPERA_PORTAL = 90
ESPERA_RESPOSTA_SEGUNDA_VIA = 45
ESPERA_INTERVENCAO_LOTE = 240
DOCUMENTO = 'input[id$="_wtCPF_CNPJ_Input"]:visible:enabled:not([readonly])'
CEP = 'input[id$="_wtInputCEP"]:visible:enabled:not([readonly])'
USUARIO = 'input[id$="_wtUserNameInput"]:visible:enabled:not([readonly])'
SENHA = 'input[id$="_wtPasswordInput"][type="password"]:visible:enabled:not([readonly])'
RESULTADO = '[id$="_wtRefreahALL"]:visible'
BAIXAR = '[id$="_wtbtnDown"]:visible'
TEXTO_EM_DIA = "PARABÉNS, VOCÊ ESTÁ COM AS CONTAS EM DIA!"
REF_CARTAO = re.compile(r"\bref\s*:\s*([a-z]{3})\s*/\s*(20\d{2})\b", re.I)
VENC_CARTAO = re.compile(r"\bvenc\w*\s*:\s*(\d{2}/\d{2}/20\d{2})\b", re.I)
VALOR_CARTAO = re.compile(r"R\$\s*[\d.]+,\d{2}")
SELETORES_CAPTCHA = (
    'iframe[title*="recaptcha challenge" i]',
    'iframe[title*="challenge" i]',
    'iframe[title*="desafio" i]',
    'iframe[src*="recaptcha/api2/bframe" i]',
    'iframe[src*="recaptcha/enterprise/bframe" i]',
    'input[name*="captcha" i]',
)
PREFIXOS_CONDOMINIO = frozenset({
    "condominio", "cond", "cd", "edificio", "edif", "ed",
    "residencial", "res", "conjunto", "conj", "do", "da", "de", "dos", "das",
})


class EmDia(Exception):
    def __init__(self, uc):
        self.uc = uc


@dataclass(frozen=True)
class ResultadoFaturas:
    uc: str
    abertas: int
    em_dia: bool
    referencias: tuple
    vencidas: tuple = ()
    detalhes: tuple = ()
    vencimentos: tuple = ()


def janela_referencias(referencia, incluir_vizinhos=False):
    if not incluir_vizinhos:
        return (referencia,)
    from datetime import date
    base = date.fromisoformat(referencia + "-01")
    return (referencia, deslocar_mes(base, -1), deslocar_mes(base, 1))


def formatar_ref_br(comp):
    return f"{comp[5:7]}/{comp[:4]}" if comp and len(comp) == 7 else str(comp or "")


def uc_corresponde(cadastro, portal, aceitar_padding=False):
    return cadastro == portal or (
        aceitar_padding and len(cadastro) < 15 and portal == cadastro.zfill(15)
    )


def normalizar_nome_condominio(texto):
    # Remove observações entre parênteses (ex.: "(Av. Brás de Pina 1421)") e número final após vírgula (ex.: ", 10").
    sem_parenteses = re.sub(r"\([^)]*\)", " ", str(texto or ""))
    sem_numero_final = re.sub(r",\s*\d+[a-z]?\s*$", " ", sem_parenteses, flags=re.I)
    tokens = re.findall(r"[a-z0-9]+", normalizar(sem_numero_final))
    nucleo = [t for t in tokens if t not in PREFIXOS_CONDOMINIO]
    return " ".join(nucleo) if nucleo else " ".join(tokens)


def palavra_distintiva_condominio(texto):
    nucleo = normalizar_nome_condominio(texto)
    palavras = [p for p in nucleo.split() if len(p) >= 4 and not p.isdigit()]
    if not palavras:
        return nucleo
    return max(palavras, key=len)


def cliente_ativo_no_cabecalho(pagina, nome_esperado):
    """Confere se o cabeçalho 'Bem vindo(a)! <CLIENTE>' da Central já exibe o condomínio alvo."""
    if not nome_esperado or not portal_light(pagina):
        return False
    with suppress(Exception):
        cab = pagina.evaluate("""() => {
            const m = (document.body?.innerText || '').match(/bem[- ]?vindo\\s*\\(a\\)!?\\s*\\n+([^\\n]{3,90})/i);
            return m ? m[1].trim() : '';
        }""")
        if cab and nome_corresponde(nome_esperado, cab):
            return True
    return False


def nome_corresponde(esperado, candidato):
    alvo_exato = normalizar(" ".join(esperado.split()))
    cand_exato = normalizar(" ".join(candidato.split()))
    if not alvo_exato or not cand_exato:
        return False
    if alvo_exato == cand_exato:
        return True
    alvo_nucleo = normalizar_nome_condominio(esperado)
    cand_nucleo = normalizar_nome_condominio(candidato)
    return bool(alvo_nucleo and len(alvo_nucleo) >= 4 and alvo_nucleo == cand_nucleo)


def interpretar_faturas(bruto):
    if not bruto:
        return None
    periodo = (bruto.get("periodo") or "").strip()
    if periodo and normalizar(periodo) not in ("0", "periodo mensal"):
        return None
    uc = re.sub(r"[.\-\s]", "", bruto.get("uc") or "")
    status = re.fullmatch(r"\s*Em Aberto\s*\(\s*(\d+)\s*\)\s*", bruto.get("status") or "", re.I)
    if not status:
        return None
    abertas = int(status[1])
    uc_valida = bool(re.fullmatch(r"[0-9]{5,15}", uc))
    if not abertas:
        if not uc_valida or bruto["cartoes"] or not bruto["emDia"]:
            return None
        return ResultadoFaturas(uc, 0, True, (), ())
    if (uc and not uc_valida) or bruto["emDia"] or len(bruto["cartoes"]) != abertas:
        return None
    referencias = []
    vencidas = []
    detalhes = []
    vencimentos = []
    for texto in bruto["cartoes"]:
        refs = REF_CARTAO.findall(texto)
        if len(refs) != 1 or refs[0][0].upper() not in MESES:
            return None
        mes, ano = refs[0]
        comp = f"{ano}-{MESES.index(mes.upper())+1:02d}"
        referencias.append(comp)
        eh_vencida = bool(re.search(r"\bvencid[ao]\b", texto, re.I))
        if eh_vencida:
            vencidas.append(comp)
        mv = VENC_CARTAO.search(texto)
        mr = VALOR_CARTAO.search(texto)
        venc_mes = f"{mv[1][6:10]}-{mv[1][3:5]}" if mv else ""
        vencimentos.append(venc_mes)
        partes = [formatar_ref_br(comp)]
        if mv:
            partes.append(f"Venc. {mv[1]}")
        if mr:
            partes.append(mr[0])
        if eh_vencida:
            partes.append("Vencida")
        detalhes.append(" · ".join(partes))
    return ResultadoFaturas(uc, abertas, False, tuple(referencias), tuple(vencidas), tuple(detalhes), tuple(vencimentos))


def inspecionar_resultado(pagina):
    if not portal_light(pagina):
        return None
    lista = pagina.locator(RESULTADO)
    if lista.count() != 1:
        return None
    return lista.evaluate(r"""(el, textoEmDia) => {
        if (el.closest('[aria-busy="true"]')) return null;
        if (/nenhum resultado encontrado/i.test(el.innerText || '')) return null;
        const visivel = e => e && e.checkVisibility({visibilityProperty: true});
        const carregando = document.querySelector('.Feedback_AjaxWait, [aria-busy="true"]');
        if (carregando && visivel(carregando)) return null;
        const busca = el.querySelector('input[id$="_wtmainSearch"]');
        const periodo = el.querySelector('input[id$="_wtMonthInput"], select[id$="_wtMonthInput"]');
        let estado = el.querySelector('select[id$="_wtFilters_wt151"]');
        if (!visivel(estado)) {
            estado = [...el.querySelectorAll('select')].find(
                s => visivel(s) && [...s.options].some(o => /em aberto/i.test(o.textContent || ''))
            ) || null;
        }
        let statusTexto = estado ? (estado.selectedOptions?.[0]?.textContent || '') : '';
        if (!statusTexto) {
            const alt = [...el.querySelectorAll('span,div,button,select,option')].find(
                e => visivel(e) && /^\s*Em Aberto\s*\(\s*\d+\s*\)\s*$/i.test(e.textContent || '')
            );
            if (alt) statusTexto = alt.textContent || '';
        }
        if (!visivel(busca) || !statusTexto) return null;
        const periodoVal = periodo ? (periodo.tagName === 'SELECT' ? (periodo.selectedOptions?.[0]?.textContent || periodo.value || '') : (periodo.value || '')) : '';
        const aviso = el.innerText.split(/\r?\n/).some(t => t.trim().toLocaleUpperCase("pt-BR") === textoEmDia);
        const botoes = [...el.querySelectorAll('[id$="_wtbtnDown"]')].filter(visivel);
        const textoCartao = (b) => {
            for (let no = b.parentElement; no && no !== el; no = no.parentElement) {
                const downs = no.querySelectorAll('[id$="_wtbtnDown"]').length;
                if (downs > 1) break;
                if (downs === 1 && /\bref\s*:/i.test(no.innerText || '')) return no.innerText;
            }
            return b.parentElement?.parentElement?.innerText || '';
        };
        return {uc: busca.value || '', periodo: periodoVal, status: statusTexto,
            emDia: aviso, cartoes: botoes.map(textoCartao)};
    }""", TEXTO_EM_DIA, timeout=1000)


def ler_resultado(pagina):
    return interpretar_faturas(inspecionar_resultado(pagina))


def pagina_oficial(pagina, modo):
    url = urlparse(pagina.url)
    oficial = urlparse(URLS[modo])
    return url.scheme == oficial.scheme and url.netloc == oficial.netloc and url.path.casefold() == oficial.path.casefold()


def aguardar_formulario(pagina, modo, interrompido, timeout=ESPERA_PORTAL):
    campos = (USUARIO, SENHA) if modo == "login" else (DOCUMENTO, CEP)
    limite = monotonic() + timeout
    while not interrompido() and not pagina.is_closed() and monotonic() < limite:
        if pagina_oficial(pagina, modo) and all(pagina.locator(campo).count() == 1 for campo in campos):
            return "formulario"
        url = urlparse(pagina.url)
        if modo == "login" and url.scheme == "https" and url.netloc == HOST:
            if pagina.get_by_text("Clientes vinculados", exact=True).and_(pagina.locator(":visible")).count():
                return "sessao"
        pagina.wait_for_timeout(250)
    return "interrompido" if interrompido() else "aguardando"


def localizar_campos_login(pagina):
    usuario = pagina.locator(USUARIO)
    if usuario.count() != 1:
        usuario = pagina.locator(
            'input[id*="UserName" i]:visible:enabled:not([readonly]), '
            'input[placeholder*="CPF" i]:visible:enabled:not([readonly]), '
            'input[placeholder*="CNPJ" i]:visible:enabled:not([readonly]), '
            'input[type="email"]:visible:enabled:not([readonly])'
        )
    senha = pagina.locator(SENHA)
    if senha.count() != 1:
        senha = pagina.locator('input[type="password"]:visible:enabled:not([readonly])')
    return usuario, senha


def valor_usuario_confere(atual, esperado):
    if atual == esperado or atual.strip() == esperado.strip():
        return True
    dig_atual = re.sub(r"\D", "", atual)
    dig_esp = re.sub(r"\D", "", esperado)
    return bool(dig_esp and dig_atual == dig_esp and len(dig_esp) in (11, 14))


def preencher_login(pagina, credenciais):
    if not credenciais or not pagina_oficial(pagina, "login"):
        return False
    usuario, senha = localizar_campos_login(pagina)
    if usuario.count() != 1 or senha.count() != 1:
        return False
    if not usuario.is_editable(timeout=2000) or not senha.is_editable(timeout=2000):
        return False
    usuario.fill(credenciais[0], timeout=2000)
    if not valor_usuario_confere(usuario.input_value(timeout=2000), credenciais[0]):
        usuario.fill("", timeout=2000)
        usuario.press_sequentially(credenciais[0], delay=30, timeout=4000)
    if not pagina_oficial(pagina, "login"):
        return False
    senha.fill(credenciais[1], timeout=2000)
    if senha.input_value(timeout=2000) != credenciais[1]:
        senha.fill("", timeout=2000)
        senha.press_sequentially(credenciais[1], delay=30, timeout=4000)
    return True


def entrar_light(pagina, credenciais, interrompido):
    """Preenche usuário e senha, aguarda a página estabilizar e clica em Entrar uma vez."""
    from playwright.sync_api import Error

    if not preencher_login(pagina, credenciais) or interrompido():
        return False
    # Aguarda o carregamento dos scripts da tela de login antes de clicar em Entrar.
    pagina.wait_for_timeout(2500)
    if interrompido() or not pagina_oficial(pagina, "login"):
        return False
    entrar = pagina.get_by_role("button", name=re.compile(r"^Entrar$", re.I)).or_(
        pagina.locator('[id$="_wtEntrar_wt27"]:visible, input[type="submit"][value*="Entrar" i]:visible, button:has-text("ENTRAR"):visible')
    )
    try:
        botao = entrar.first
        botao.click(timeout=8000, trial=True)
        if interrompido() or not pagina_oficial(pagina, "login"):
            return False
        usuario, senha = localizar_campos_login(pagina)
        if (not valor_usuario_confere(usuario.input_value(timeout=2000), credenciais[0])
                or senha.input_value(timeout=2000) != credenciais[1]):
            return False
        botao.click(timeout=5000, no_wait_after=True)
        pagina.wait_for_timeout(1500)
        return True
    except Error:
        return "preenchido"


def preencher_segunda_via(pagina, dados):
    if not pagina_oficial(pagina, "segunda_via"):
        return []
    documento = dados.get("cnpj") or dados.get("cpf")
    campos = [
        (pagina.locator(seletor), valor, rotulo)
        for seletor, valor, rotulo in (
        (DOCUMENTO, documento, "CNPJ" if dados.get("cnpj") else "CPF"),
        (CEP, dados.get("cep"), "CEP"),
        ) if valor
    ]

    def confere(campo, valor):
        return re.sub(r"\D", "", campo.input_value(timeout=2000)) == valor

    for campo, valor, _ in campos:
        if campo.count() == 1 and campo.is_editable(timeout=2000) and not confere(campo, valor):
            campo.fill(valor, timeout=2000)
    for campo, valor, _ in campos:
        if campo.count() == 1 and campo.is_editable(timeout=2000) and not confere(campo, valor):
            campo.fill("", timeout=2000)
            campo.press_sequentially(valor, delay=35, timeout=3000)
    return [rotulo for campo, valor, rotulo in campos if campo.count() == 1 and confere(campo, valor)]


def prosseguir_segunda_via(pagina, interrompido):
    from playwright.sync_api import Error

    if not pagina_oficial(pagina, "segunda_via") or interrompido():
        return False
    botao = pagina.get_by_role("button", name=re.compile(r"^Prosseguir$", re.I))
    try:
        botao.click(timeout=10000, trial=True)
        if not pagina_oficial(pagina, "segunda_via") or interrompido():
            return False
        botao.click(timeout=5000)
    except Error:
        return False
    return True


def caminhos_acesso(entrada, dados):
    if entrada != "automatico":
        return [entrada, "login" if entrada == "segunda_via" else "segunda_via"]
    if dados.get("cep") and (dados.get("cnpj") or dados.get("cpf")):
        alternativa = ["segunda_via_cpf"] if dados.get("cpf") and dados.get("cnpj") else []
        return ["segunda_via", *alternativa, "login"]
    return ["login", "segunda_via"]



def definir_estado_janela(sessao, pagina, estado):
    """Minimiza ou restaura a janela do Edge via CDP sem usar modo headless."""
    with suppress(Exception):
        cdp = sessao.new_cdp_session(pagina)
        try:
            janela = cdp.send("Browser.getWindowForTarget")
            cdp.send("Browser.setWindowBounds", {
                "windowId": janela["windowId"],
                "bounds": {"windowState": estado},
            })
        finally:
            with suppress(Exception):
                cdp.detach()


def _botoes_visiveis(pagina):
    with suppress(Exception):
        return pagina.evaluate("""() => {
            const vis = e => e && e.checkVisibility({visibilityProperty: true, opacityProperty: true});
            const els = document.querySelectorAll('button, a, input[type="button"], input[type="submit"], [role="button"]');
            const textos = [];
            for (const el of els) {
                if (!vis(el)) continue;
                const t = (el.getAttribute('aria-label') || el.innerText || el.value || '').trim();
                if (t && t.length <= 60) textos.push(t);
                if (textos.length >= 35) break;
            }
            return [...new Set(textos)];
        }""") or []
    return []


def _executar_acao_ia(pagina, acao, texto):
    if acao == "pressionar_escape":
        with suppress(Exception):
            pagina.keyboard.press("Escape")
            pagina.wait_for_timeout(400)
            return True
    elif acao == "clicar_texto" and texto:
        alvo = pagina.get_by_role("button", name=texto, exact=True).or_(
            pagina.get_by_role("link", name=texto, exact=True)
        ).or_(pagina.get_by_text(texto, exact=True)).and_(pagina.locator(":visible"))
        if alvo.count() >= 1:
            with suppress(Exception):
                alvo.first.click(timeout=3000, no_wait_after=True)
                pagina.wait_for_timeout(500)
                return True
    return False


@contextmanager
def abrir_edge(perfil, headless=False):
    from playwright.sync_api import Error, sync_playwright

    try:
        with sync_playwright() as navegador:
            # Sempre abre o Edge real (evita bloqueios de headless); se headless=True, minimiza via CDP.
            sessao = navegador.chromium.launch_persistent_context(
                str(perfil), channel="msedge", headless=False, accept_downloads=True,
                chromium_sandbox=True, timeout=20000,
            )
            try:
                if headless and sessao.pages:
                    definir_estado_janela(sessao, sessao.pages[0], "minimized")
                yield sessao
            finally:
                with suppress(Error):
                    sessao.close()
    except Error:
        raise Falha("O Edge não concluiu a captura. Confira a janela da Light.") from None


def url_light_segura(url_texto):
    try:
        u = urlsplit(str(url_texto or ""))
        return (
            u.scheme == "https"
            and (u.hostname or "").casefold() == HOST
            and u.port in (None, 443)
            and not u.username
            and not u.password
        )
    except ValueError:
        return False


def portal_light(pagina):
    return url_light_segura(pagina.url)


def tem_captcha(pagina):
    if not portal_light(pagina):
        return False
    for seletor in SELETORES_CAPTCHA:
        loc = pagina.locator(seletor)
        for i in range(min(loc.count(), 5)):
            with suppress(Exception):
                el = loc.nth(i)
                if not el.is_visible():
                    continue
                if seletor.startswith("iframe"):
                    caixa = el.bounding_box()
                    if not caixa or caixa["width"] < 150 or caixa["height"] < 150:
                        continue
                return True
    return False


def esta_carregando(pagina):
    """Detecta overlays de carregamento do OutSystems para aguardar com calma antes de clicar."""
    if not portal_light(pagina):
        return False
    seletores = (
        '[aria-busy="true"]:visible',
        '.Feedback_AjaxWait:visible',
        '[class*="loading" i]:visible',
        '[class*="loader" i]:visible',
        '[class*="spinner" i]:visible',
    )
    for seletor in seletores:
        loc = pagina.locator(seletor)
        for i in range(min(loc.count(), 3)):
            with suppress(Exception):
                el = loc.nth(i)
                if el.is_visible():
                    caixa = el.bounding_box()
                    if caixa and caixa["width"] >= 16 and caixa["height"] >= 16:
                        return True
    return False


def erro_login(pagina):
    if not pagina_oficial(pagina, "login"):
        return False
    mensagens = pagina.locator('.Feedback_Message_Error:visible, [id*="wtFeedback_Message"]:visible, [role="alert"]:visible')
    for i in range(min(mensagens.count(), 5)):
        with suppress(Exception):
            texto = normalizar(mensagens.nth(i).inner_text(timeout=500))
            if any(p in texto for p in ("invalido", "invalida", "incorret", "nao encontrad", "bloquead", "expirad")):
                return True
    return False


def fechar_campanha(pagina):
    """Fecha modais de campanha/pesquisa sobre a Central sem tocar em formulários ou erros."""
    if not portal_light(pagina) or pagina_oficial(pagina, "login"):
        return False
    if pagina_oficial(pagina, "segunda_via") and aviso_acesso_rapido(pagina):
        return False
    nao_obrigada = pagina.locator(
        'button:has-text("NÃO, OBRIGADA"):visible, '
        'button:has-text("Não, obrigada"):visible, '
        'button:has-text("NÃO, OBRIGADO"):visible, '
        'a:has-text("NÃO, OBRIGADA"):visible'
    )
    if nao_obrigada.count() >= 1:
        with suppress(Exception):
            nao_obrigada.first.click(timeout=2000, no_wait_after=True)
            pagina.wait_for_timeout(300)
            return True
    botoes = pagina.locator(
        '[role="dialog"]:visible button[aria-label*="fechar" i], '
        '[role="dialog"]:visible button:has-text("×"), '
        '[class*="Modal"]:visible [class*="close" i], '
        '[class*="Modal"]:visible button:has-text("×"), '
        '[class*="Popup"]:visible [class*="close" i], '
        '[id*="wtModal"]:visible a:has-text("×"), '
        '[id*="wtModal"]:visible button:has-text("Fechar")'
    )
    for i in range(min(botoes.count(), 4)):
        botao = botoes.nth(i)
        with suppress(Exception):
            if botao.is_visible():
                # Não fechar o seletor inicial de empresas.
                eh_empresa = botao.evaluate("""el => {
                    const m = el.closest('[role="dialog"], [class*="Modal"], [id*="wtModal"]');
                    return Boolean(m && /CNPJ\\s*:/i.test(m.innerText || ''));
                }""", timeout=500)
                if not eh_empresa:
                    botao.click(timeout=2000, no_wait_after=True)
                    pagina.wait_for_timeout(300)
                    return True
    return False


def selecionar_uc_na_central(pagina, codigo, aceitar_padding, interrompido):
    """Quando o cliente possui várias UCs, tenta selecionar a UC alvo no dropdown da Central.
    Retorna: 'selecionada' se clicou e confirmou a UC, 'ausente' se o dropdown abriu mas não
    contém a UC cadastrada, ou False se não conseguiu interagir.
    """
    from playwright.sync_api import Error

    if not portal_light(pagina) or interrompido():
        return False
    atual = ler_resultado(pagina)
    if atual and uc_corresponde(codigo, atual.uc, aceitar_padding):
        return "ja_ativa"
    campo = pagina.locator(RESULTADO).locator('input[id$="_wtmainSearch"]:visible:enabled:not([readonly])')
    if campo.count() != 1:
        return False
    candidatos = [codigo.zfill(15), codigo] if (aceitar_padding and len(codigo) < 15) else [codigo]
    viu_opcoes_ou_vazio = False
    antes_bruto = None
    with suppress(Error):
        antes_bruto = inspecionar_resultado(pagina)
    antes_era_em_dia = bool(
        antes_bruto
        and antes_bruto.get("emDia")
        and not antes_bruto.get("cartoes")
        and re.fullmatch(r"\s*Em Aberto\s*\(\s*0\s*\)\s*", antes_bruto.get("status") or "", re.I)
    )

    def _estado_igual(a, b):
        if not a or not b:
            return False
        return (
            a.get("status") == b.get("status")
            and bool(a.get("emDia")) == bool(b.get("emDia"))
            and (a.get("cartoes") or []) == (b.get("cartoes") or [])
        )

    for valor in dict.fromkeys(candidatos):
        if interrompido():
            return False
        respostas_light = []
        capturando = [False]

        def _ouvir_resposta(resp):
            if not capturando[0]:
                return
            with suppress(Exception):
                if url_light_segura(resp.url) and resp.request.resource_type in ("xhr", "fetch", "document"):
                    respostas_light.append(resp.status)

        pagina.on("response", _ouvir_resposta)
        try:
            campo.click(timeout=3000)
            campo.fill("", timeout=2000)
            campo.fill(valor, timeout=3000)
            pagina.wait_for_timeout(700)
            # Marca o container atual antes do clique para detectar se o OutSystems realmente fez AJAX refresh.
            token_dom = f"sinai_{monotonic()}"
            with suppress(Error):
                pagina.locator(RESULTADO).evaluate("(el, t) => { el.__sinaiTrocaToken = t; }", token_dom, timeout=500)
            # Localiza item do dropdown cujo texto começa com o número da UC alvo (ex.: "000013845405922 - AV BRAZ...").
            uc_sem_zeros = codigo.lstrip("0") or codigo
            padrao_uc_op = re.compile(rf"^\s*0*{re.escape(uc_sem_zeros)}\s*(?:-|$)")
            direto = pagina.locator(RESULTADO).get_by_text(padrao_uc_op).and_(pagina.locator(":visible"))
            clicou = False
            if direto.count() >= 1:
                for i in range(min(direto.count(), 5)):
                    cand = direto.nth(i)
                    tag = cand.evaluate("e => e.tagName", timeout=500)
                    if tag not in ("INPUT", "TEXTAREA"):
                        capturando[0] = True
                        cand.click(timeout=3000, no_wait_after=True)
                        clicou = True
                        break
            if not clicou:
                opcoes = pagina.locator(RESULTADO).locator(
                    '[role="option"]:visible, [class*="autocomplete" i] li:visible, '
                    '[class*="dropdown" i] [class*="item" i]:visible, '
                    '[id*="wtList"]:visible a:visible, [id*="wtList"]:visible > div:visible'
                )
                for i in range(min(opcoes.count(), 20)):
                    opcao = opcoes.nth(i)
                    texto_op = (opcao.inner_text(timeout=500) or "").strip()
                    m = re.match(r"^([0-9.\-]{5,20})\s*(?:-|$)", texto_op)
                    if not m:
                        continue
                    viu_opcoes_ou_vazio = True
                    uc_op = re.sub(r"\D", "", m[1])
                    if uc_op and uc_corresponde(codigo, uc_op, aceitar_padding):
                        capturando[0] = True
                        opcao.click(timeout=3000, no_wait_after=True)
                        clicou = True
                        break
            if not clicou:
                # Verifica se apareceu "Nenhum resultado encontrado." no dropdown.
                if pagina.locator(RESULTADO).get_by_text("Nenhum resultado encontrado", exact=False).count() > 0:
                    viu_opcoes_ou_vazio = True
                # Nunca deixar uma UC digitada sem seleção real no campo (evita falso "Em dia").
                with suppress(Error):
                    campo.fill("", timeout=2000)
                    campo.press("Escape", timeout=1000)
                continue

            def _atualizou():
                if respostas_light:
                    return True
                with suppress(Error):
                    if pagina.locator(RESULTADO).count() == 1:
                        atual_tok = pagina.locator(RESULTADO).evaluate("el => el.__sinaiTrocaToken || ''", timeout=500)
                        if atual_tok != token_dom:
                            return True
                        atual_bruto = inspecionar_resultado(pagina)
                        if atual_bruto and antes_bruto and not _estado_igual(antes_bruto, atual_bruto):
                            return True
                return False

            # Aguarda o portal realmente iniciar/concluir o refresh após o clique (evita ler DOM antigo como "Em dia").
            atualizou = False
            prazo_refresh = monotonic() + 2.5
            while not interrompido() and monotonic() < prazo_refresh:
                if _atualizou():
                    atualizou = True
                    break
                pagina.wait_for_timeout(250)

            # Se o clique no item não disparou requisição/refresh, tenta acionar Enter / lupa no campo de busca.
            if not atualizou and not interrompido():
                with suppress(Error):
                    campo.press("Enter", timeout=1500)
                lupa = pagina.locator(RESULTADO).locator(
                    '[id*="Search" i] a:visible, [id*="Search" i] button:visible, '
                    '[class*="search" i] i:visible, [class*="search" i] svg:visible'
                )
                if lupa.count() >= 1:
                    with suppress(Error):
                        lupa.first.click(timeout=1500, no_wait_after=True)
                prazo_refresh = monotonic() + 3.5
                while not interrompido() and monotonic() < prazo_refresh:
                    if _atualizou():
                        atualizou = True
                        break
                    pagina.wait_for_timeout(250)

            if atualizou:
                pagina.wait_for_timeout(900)
            limite = monotonic() + 8
            while not interrompido() and monotonic() < limite:
                res = ler_resultado(pagina)
                if res and uc_corresponde(codigo, res.uc, aceitar_padding):
                    if not res.em_dia:
                        return "selecionada"
                    if antes_era_em_dia:
                        # A tela inicial limpa (antes de qualquer filtro) já mostrava Em Aberto (0) / Em dia
                        # para todas as UCs deste CPF/CNPJ; o dropdown apenas confirmou que a UC alvo existe aqui.
                        return "em_dia_confirmado"
                    if atualizou:
                        # Confirma estabilidade antes de aceitar "Em dia" após troca de UC.
                        pagina.wait_for_timeout(1200)
                        res2 = ler_resultado(pagina)
                        if res2 and uc_corresponde(codigo, res2.uc, aceitar_padding):
                            return "selecionada"
                pagina.wait_for_timeout(400)
            # Se não houve refresh real do portal, limpa o campo para impedir falso "Em dia" com DOM antigo.
            with suppress(Error):
                campo.fill("", timeout=2000)
                campo.press("Escape", timeout=1000)
        except Error:
            continue
        finally:
            with suppress(Exception):
                pagina.remove_listener("response", _ouvir_resposta)
    return "ausente" if viu_opcoes_ou_vazio else False


def voltar_portal(pagina):
    if not portal_light(pagina):
        return False
    nome = re.compile(r"^(?:arrow_back\s*)?Voltar$", re.I)
    voltar = pagina.get_by_role("link", name=nome)
    sufixo = "_wtLinkVoltar_wt29" if pagina_oficial(pagina, "segunda_via") else "_wtLinkVoltar_wt7"
    link_cabecalho = voltar.and_(pagina.locator(f'a[id$="{sufixo}"]'))
    if link_cabecalho.count() == 1:
        controle = link_cabecalho
    elif voltar.count() == 1:
        controle = voltar
    else:
        controle = voltar.or_(pagina.get_by_role("button", name=nome))
    if controle.count() != 1:
        return False
    controle.click(timeout=5000, no_wait_after=True)
    return True


def abrir_segunda_via(pagina, interrompido):
    # A 2ª via rápida da Light deve SEMPRE abrir fora do login do síndico/administradora e sem
    # sessão residual: tanto o login ativo quanto cookies de consultas anteriores fazem o portal
    # misturar/ocultar faturas e cair no falso positivo "Em dia".
    with suppress(Exception):
        if portal_light(pagina):
            pagina.evaluate("() => { try { sessionStorage.clear(); localStorage.clear(); } catch (e) {} }", timeout=1000)
    with suppress(Exception):
        try:
            pagina.context.clear_cookies(domain=HOST)
        except TypeError:
            pagina.context.clear_cookies()
    if not interrompido():
        pagina.goto(URLS["segunda_via"], wait_until="commit", timeout=60000)


def clientes_vinculados(pagina):
    controle = pagina.get_by_role("link", name="Clientes vinculados", exact=True).or_(
        pagina.get_by_role("button", name="Clientes vinculados", exact=True)
    )
    if controle.count():
        return controle
    return pagina.get_by_text("Clientes vinculados", exact=True).and_(pagina.locator(":visible"))


def selecionar_empresa_inicial(pagina, cnpj, interrompido, nome=""):
    """Seleciona a empresa no modal inicial após o login (em frame ou página principal).
    Tenta o CNPJ/nome do condomínio alvo; se não estiver listado, entra pela primeira empresa
    para seguir depois via Clientes vinculados.
    """
    if not pagina_oficial(pagina, "login"):
        return False
    candidatos_cnpj = []
    candidatos_nome = []
    primeiro_botao = None
    for quadro in pagina.frames:
        if not portal_light(quadro):
            continue
        botoes = quadro.locator('[id*="_wtListRecords2_ctl"][id$="_wt36"]:visible')
        if botoes.count() == 0:
            botoes = quadro.locator('[id*="_wtListRecords"][id*="ctl"] a:visible, [id*="_wtListRecords"][id*="ctl"] button:visible')
        if botoes.count() == 0:
            continue
        textos = botoes.evaluate_all("""els => els.map(e => {
            for (let no=e.parentElement; no && no !== document.body; no=no.parentElement) {
                if (/CNPJ\\s*:/i.test(no.innerText || '') && no.innerText.length < 400) return no.innerText;
            }
            return '';
        })""")
        for indice, texto in enumerate(textos):
            if not texto:
                continue
            botao = botoes.nth(indice)
            if primeiro_botao is None:
                primeiro_botao = botao
            if cnpj:
                documentos = re.findall(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b", texto)
                if {re.sub(r"\D", "", numero) for numero in documentos} == {cnpj}:
                    candidatos_cnpj.append(botao)
            if nome:
                linhas_texto = [l.strip() for l in texto.splitlines() if l.strip()]
                if any(nome_corresponde(nome, l) for l in linhas_texto):
                    candidatos_nome.append(botao)
    if interrompido():
        return False
    alvo = None
    if len(candidatos_cnpj) == 1:
        alvo = candidatos_cnpj[0]
    elif len(candidatos_nome) == 1:
        alvo = candidatos_nome[0]
    elif primeiro_botao is not None:
        alvo = primeiro_botao
    if alvo is None:
        return False
    with suppress(Error):
        alvo.scroll_into_view_if_needed(timeout=2000)
    alvo.click(timeout=5000, no_wait_after=True)
    return True


def localizar_cliente(pagina, pular, nome, cnpj, log=None, ia_chave=None, cpf=""):
    """Troca apenas para um vínculo identificado no painel autenticado.
    Usa cascata inteligente: CNPJ -> nome limpo -> palavra distintiva (+ Gemini se ambíguo)
    e tenta a aba 'Para você' se houver CPF e não encontrar em 'Para empresa'.
    """
    from playwright.sync_api import Error, TimeoutError

    def registrar(etapa, **extra):
        if log:
            with suppress(Exception):
                log(etapa, **extra)

    # A URL pode permanecer em /Portal/Clientes_Vinculados.aspx mesmo exibindo a Central de Faturas.
    # Por isso, sempre clicar no menu "Clientes vinculados" se o campo de pesquisa não estiver visível.
    campo_visivel = pagina.locator('input[placeholder*="Nome/CNPJ" i]:visible:enabled:not([readonly]), input[placeholder*="Nome/CPF" i]:visible:enabled:not([readonly])')
    if campo_visivel.count() == 0:
        menu = clientes_vinculados(pagina)
        if pular() or not portal_light(pagina) or menu.count() < 1:
            registrar("clientes_menu_ausente")
            return False
        menu.first.click(timeout=5000, no_wait_after=True)
        limite_tela = monotonic() + 25
        while not pular() and monotonic() < limite_tela:
            if campo_visivel.count() >= 1:
                break
            pagina.wait_for_timeout(400)
    if not portal_light(pagina):
        return False

    # Aguarda o OutSystems concluir o carregamento inicial da página antes de interagir.
    limite_carga = monotonic() + 10
    while not pular() and monotonic() < limite_carga and esta_carregando(pagina):
        pagina.wait_for_timeout(400)
    pagina.wait_for_timeout(600)

    def selecionar_aba(padrao_aba):
        tab = pagina.get_by_role("tab", name=re.compile(padrao_aba, re.I)).and_(pagina.locator(":visible"))
        if tab.count() >= 1 and tab.first.get_attribute("aria-selected") != "true":
            with suppress(Exception):
                tab.first.click(timeout=3000)
                pagina.wait_for_timeout(600)
                return True
        return False

    def localizar_controles_busca():
        busca = pagina.locator(
            'input[placeholder*="Nome/CNPJ" i]:visible:enabled:not([readonly]), '
            'input[placeholder*="Nome/CPF" i]:visible:enabled:not([readonly])'
        )
        try:
            busca.first.wait_for(state="visible", timeout=8000)
        except TimeoutError:
            busca = pagina.get_by_placeholder("Pesquisar por Nome", exact=False).and_(
                pagina.locator("input:visible:enabled:not([readonly])")
            )
            try:
                busca.first.wait_for(state="visible", timeout=5000)
            except TimeoutError:
                registrar("clientes_campo_busca_ausente")
                return None, None
        # Garantir que "Somente Iniciado com" esteja desmarcado para permitir busca por parte do nome.
        chk = pagina.get_by_label(re.compile(r"somente\s+iniciado\s+com", re.I)).and_(pagina.locator(":visible"))
        if chk.count() >= 1:
            with suppress(Exception):
                if chk.first.is_checked():
                    chk.first.uncheck(timeout=2000)
        pesquisar = pagina.locator('[id$="_wtBtnProximaEtapa"]:visible')
        if pesquisar.count() == 0:
            pesquisar = pagina.get_by_role("button", name=re.compile(r"^Pesquisar$", re.I)).or_(
                pagina.get_by_role("link", name=re.compile(r"^Pesquisar$", re.I))
            ).or_(pagina.locator('input[type="submit"][value*="Pesquisar" i], a:has-text("PESQUISAR"), button:has-text("PESQUISAR")')).and_(pagina.locator(":visible"))
        if pesquisar.count() == 0:
            registrar("clientes_botao_pesquisar_ausente")
            return None, None
        return busca.first, pesquisar.first

    def executar_busca(campo_busca, botao_pesquisar, termo):
        for tentativa in range(2):
            try:
                campo_busca.click(timeout=4000)
                campo_busca.fill("", timeout=3000)
                campo_busca.fill(termo, timeout=5000)
                if not campo_busca.input_value(timeout=2000).strip():
                    campo_busca.press_sequentially(termo, delay=30, timeout=5000)
                break
            except Error:
                if tentativa == 1:
                    raise
                pagina.wait_for_timeout(700)
        try:
            with pagina.expect_response(
                lambda r: r.request.method == "POST" and url_light_segura(r.url)
                and urlparse(r.url).path.casefold().endswith("/clientes_vinculados.aspx"),
                timeout=12000,
            ):
                botao_pesquisar.click(timeout=5000, no_wait_after=True)
        except TimeoutError:
            pass
        pagina.wait_for_timeout(1000)

    def tentar_selecionar_resultado(buscou_por_doc):
        nome_acesso = re.compile(r"^Acessar cliente$", re.I)
        botoes = pagina.get_by_role("link", name=nome_acesso).or_(
            pagina.get_by_role("button", name=nome_acesso)
        ).or_(pagina.locator('a:has-text("ACESSAR CLIENTE"), button:has-text("ACESSAR CLIENTE"), input[value*="ACESSAR CLIENTE" i]')).and_(pagina.locator(":visible"))
        ia_usada = False
        limite_res = monotonic() + 7
        while not pular() and portal_light(pagina) and monotonic() < limite_res:
            if esta_carregando(pagina):
                pagina.wait_for_timeout(500)
                continue
            encontrados = []
            textos = botoes.evaluate_all("""els => els.map(e => {
                let no = e.parentElement;
                while (no && no !== document.body) {
                    if (no.id.match(/wtListRecordsEmpresa_ctl\\d+$/) || no.tagName === 'TR') return no.innerText;
                    no = no.parentElement;
                }
                const alvos = ('a,button,[role="button"],input[type="submit"]');
                let ultimo = '';
                for (let p=e.parentElement; p && p !== document.body; p=p.parentElement) {
                    const acessos = [...p.querySelectorAll(alvos)].filter(x => (x.innerText || x.value || '').trim().toUpperCase() === 'ACESSAR CLIENTE');
                    if (acessos.length !== 1 || p.innerText.length > 600) break;
                    ultimo = p.innerText;
                }
                return ultimo;
            })""")
            for indice, texto in enumerate(textos):
                documentos = {re.sub(r"\D", "", n) for n in re.findall(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b", texto)}
                linhas_texto = [linha.strip() for linha in texto.splitlines() if linha.strip()]
                if (cnpj in documentos if cnpj and documentos else any(nome_corresponde(nome, linha) for linha in linhas_texto)):
                    encontrados.append(indice)
            if not encontrados and buscou_por_doc and len(textos) == 1:
                encontrados = [0]
            # Se o condomínio JÁ é o cliente ativo na sessão, a Light oculta "ACESSAR CLIENTE" e mostra só "DESVINCULAR CLIENTE".
            if not encontrados and len(textos) == 0:
                desv = pagina.get_by_role("link", name=re.compile(r"^Desvincular cliente$", re.I)).or_(
                    pagina.get_by_role("button", name=re.compile(r"^Desvincular cliente$", re.I))
                ).or_(pagina.locator('a:has-text("DESVINCULAR CLIENTE"), button:has-text("DESVINCULAR CLIENTE")')).and_(pagina.locator(":visible"))
                if desv.count() == 1:
                    texto_ativo = desv.first.evaluate("""e => {
                        for (let p=e.parentElement; p && p !== document.body; p=p.parentElement) {
                            if (p.innerText.length > 600) break;
                            if (/v[ií]nculo/i.test(p.innerText)) return p.innerText;
                        }
                        return e.parentElement?.parentElement?.innerText || '';
                    }""")
                    linhas_at = [l.strip() for l in (texto_ativo or "").splitlines() if l.strip()]
                    if (buscou_por_doc or any(nome_corresponde(nome, l) for l in linhas_at)) and not pular():
                        registrar("cliente_ja_ativo")
                        limite_volta = monotonic() + 12
                        while not pular() and portal_light(pagina) and monotonic() < limite_volta:
                            if not esta_carregando(pagina) and voltar_portal(pagina):
                                pagina.wait_for_timeout(1500)
                                return True
                            pagina.wait_for_timeout(400)
                        return False
                # Sem resultados nesta busca — avançar para o próximo termo da cascata.
                return False
            if not encontrados and ia_chave and not ia_usada and len(textos) >= 1:
                ia_usada = True
                idx_ia = desambiguar_cliente(ia_chave, nome, textos)
                if idx_ia is not None:
                    registrar("ia_cliente_desambiguado", indice=idx_ia)
                    encontrados = [idx_ia]
            if len(encontrados) == 1 and not pular():
                try:
                    with pagina.expect_response(
                        lambda r: r.request.method == "POST" and url_light_segura(r.url)
                        and urlparse(r.url).path.casefold().endswith("/clientes_vinculados.aspx"),
                        timeout=12000,
                    ):
                        botoes.nth(encontrados[0]).click(timeout=5000, no_wait_after=True)
                except TimeoutError:
                    pass
                pagina.wait_for_timeout(1500)
                limite_volta = monotonic() + 15
                while not pular() and portal_light(pagina) and monotonic() < limite_volta:
                    if not urlparse(pagina.url).path.casefold().endswith("/clientes_vinculados.aspx"):
                        return True
                    if not esta_carregando(pagina) and voltar_portal(pagina):
                        pagina.wait_for_timeout(1500)
                        return True
                    pagina.wait_for_timeout(500)
                return False
            if ia_usada or not ia_chave:
                return False
            pagina.wait_for_timeout(400)
        return False

    # Monta cascata ordenada de tentativas sem duplicar termos.
    nucleo = normalizar_nome_condominio(nome)
    palavra = palavra_distintiva_condominio(nome)
    tentativas = []
    if cnpj:
        tentativas.append((r"^Para empresa$", cnpj, True, "cnpj"))
    if nucleo:
        tentativas.append((r"^Para empresa$", nucleo, False, "nome"))
    if palavra and palavra != nucleo:
        tentativas.append((r"^Para empresa$", palavra, False, "palavra_chave"))
    if cpf:
        tentativas.append((r"^Para voc[eê]$", cpf, True, "cpf"))

    for aba_padrao, termo, eh_doc, rotulo in tentativas:
        if pular() or not portal_light(pagina):
            return False
        selecionar_aba(aba_padrao)
        campo_busca, botao_pesquisar = localizar_controles_busca()
        if not campo_busca or not botao_pesquisar:
            return False
        executar_busca(campo_busca, botao_pesquisar, termo)
        registrar("clientes_busca_enviada", por=rotulo)
        if tentar_selecionar_resultado(eh_doc):
            return True
    return False


def aviso_acesso_rapido(pagina):
    if not pagina_oficial(pagina, "segunda_via") or pagina.locator(RESULTADO).count():
        return False
    modal = pagina.locator('[id$="_wtErrorModal_block_wtModalWrapper"]:visible')
    if modal.count() == 1:
        if modal.evaluate("""e => {
            if (!e.checkVisibility({opacityProperty:true, visibilityProperty:true})) return false;
            const r = e.getBoundingClientRect();
            const emFrente = document.elementFromPoint(r.left+r.width/2, r.top+r.height/2);
            return e.contains(emFrente) && e.innerText.trim().length > 30 && /atenção/i.test(e.innerText);
        }""", timeout=1000):
            return True
    # Banner inline de erro (ex.: "Dados de autenticação inválidos.")
    return bool(pagina.evaluate(r"""() => {
        const padrao = /dados de autentica[çc][ãa]o inv[áa]lidos|cpf\/cnpj inv[áa]lido|cep inv[áa]lido|n[ãa]o encontrado|n[ãa]o foi poss[íi]vel|nenhuma instala[çc][ãa]o|cliente n[ãa]o localizado/i;
        const visivel = e => e && e.checkVisibility({opacityProperty: true, visibilityProperty: true});
        const candidatos = document.querySelectorAll(
            '[role="alert"], [class*="error" i], [class*="danger" i], [class*="alert" i], ' +
            '[class*="Feedback_Message"], [id*="Error" i], [id*="Alerta" i], [id*="Mensagem" i]'
        );
        for (const el of candidatos) {
            if (visivel(el) && padrao.test(el.innerText || '')) return true;
        }
        return padrao.test(document.body?.innerText || '');
    }"""))


def receber_pdf(perfil: Path, entrada, cancelar, informar, receber, dados=None,
                trocar=None, rota=None, credenciais=None, mostrar=None,
                codigo=None, referencia=None, aceitar_padding=False,
                sessao_compartilhada=None, nome_cliente="", headless=False,
                diagnostico=None, ia_chave=None, janela_meses=False,
                ao_descartar_outra_uc=None, meses_ja_vinculados=None,
                outras_abertas_out=None):
    from playwright.sync_api import Error

    dados = dados or {}
    caminhos = caminhos_acesso(entrada, dados)
    downloads = []
    pdfs_http = []
    observadas = []
    aguardando_pdf = [False]
    receber_download = downloads.append

    def log(etapa, **extra):
        if diagnostico:
            with suppress(Exception):
                diagnostico(etapa, **extra)

    def interrompido():
        return cancelar.is_set() or (trocar is not None and trocar.is_set())

    def receber_resposta(resp):
        if not aguardando_pdf[0]:
            return
        with suppress(Exception):
            if resp.status != 200 or not url_light_segura(resp.url):
                return
            ct = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
            if ct == "application/pdf":
                corpo = resp.body()
                if 0 < len(corpo) <= MAX_PDF and corpo.startswith(b"%PDF-"):
                    pdfs_http.append(corpo)
                    log("pdf_http_capturado", metodo=resp.request.method, caminho=urlparse(resp.url).path)

    def observar(pagina):
        pagina.on("download", receber_download)
        pagina.on("response", receber_resposta)
        observadas.append(pagina)

    def abrir(pagina, destino):
        modo = "segunda_via" if destino == "segunda_via_cpf" else destino
        tela = "login" if modo == "login" else "segunda via"
        informar(f"Aguardando a página de {tela} da Light carregar no Edge…")
        log("abrir_destino", destino=destino, modo=modo)
        if mostrar is None and not headless:
            pagina.bring_to_front()
        if modo == "login":
            if not (portal_light(pagina) and clientes_vinculados(pagina).count() == 1):
                if pagina_oficial(pagina, "segunda_via") and pagina.locator(RESULTADO).count():
                    with suppress(Error):
                        voltar_portal(pagina)
                pagina.goto(URLS[modo], wait_until="commit", timeout=60000)
        else:
            abrir_segunda_via(pagina, interrompido)
        estado = aguardar_formulario(pagina, modo, interrompido)
        if interrompido():
            return False
        if estado == "aguardando":
            raise Falha(f"A página de {tela} não disponibilizou o formulário.")
        if modo == "login":
            cred = None
            if estado == "formulario" and credenciais:
                try:
                    cred = credenciais()
                except (Error, OSError):
                    cred = None
            if not cred and estado == "formulario":
                log("login_sem_credenciais")
                informar("Nenhum login salvo para este condomínio ou padrão. Salve em Integrações ou entre manualmente no Edge.")
                return False
            try:
                enviado_login = estado == "formulario" and entrar_light(pagina, cred, interrompido)
            except (Error, OSError):
                enviado_login = False
            if enviado_login is True:
                log("login_enviado")
                informar("Cliquei em Entrar. Se a Light pedir CAPTCHA ou a escolha da empresa inicial, conclua no Edge. Depois o Sinai procura o condomínio em Clientes vinculados.")
            elif enviado_login in ("captcha", "preenchido"):
                log("login_preenchido_aguardando_operador")
                if not headless:
                    with suppress(Error):
                        pagina.bring_to_front()
                informar("Usuário e senha preenchidos. Clique em Entrar (e resolva o reCAPTCHA, se solicitado) no Edge. Depois o Sinai continua automaticamente.")
            elif estado == "sessao":
                log("login_sessao_ativa")
                informar("Sessão da Light já ativa. Procurando o condomínio em Clientes vinculados…")
            else:
                log("login_campos_nao_preenchidos")
                informar("Entre na Light e selecione um cliente inicial se solicitado. O Sinai vai procurar o condomínio em Clientes vinculados.")
            return False
        valores = {**dados, "cnpj": ""} if destino == "segunda_via_cpf" else dados
        campos = preencher_segunda_via(pagina, valores)
        if len(campos) == 2 and prosseguir_segunda_via(pagina, interrompido):
            informar("Dados enviados à Light. Verificando a UC e as faturas em aberto…")
            return True
        if entrada == "automatico" and caminhos and not interrompido():
            raise Falha("Não foi possível enviar CPF ou CNPJ e CEP pela segunda via.")
        informar("Confira CPF ou CNPJ e CEP no Edge e clique em Prosseguir.")
        return False

    def consultar(pagina, destino):
        enviado = abrir(pagina, destino)
        prazo_resposta = monotonic() + ESPERA_RESPOSTA_SEGUNDA_VIA if enviado else None
        prazo_intervencao = monotonic() + (ESPERA_INTERVENCAO_LOTE if mostrar is not None else 600)
        tentativa_vinculo = False
        vinculo_confirmado = False
        vinculo_em = None
        ia_bloqueio_tentada = False
        ia_central_tentada = False
        tentativa_troca_uc = False
        usou_filtro_uc = False
        indices_testados = set()
        outras_ucs_salvas = []
        verificando_pdf = False
        alvos_ref_atual = janela_referencias(referencia, janela_meses) if referencia else ()
        tentativas_empresa_inicial = 0
        empresa_inicial_em = 0.0
        captcha_avisado = False
        prazo_download = None
        ref_baixada = referencia
        vencidas_aviso = ()
        outras_abertas_aviso = ()
        resultado_anterior = None
        observado_em = 0
        uc_vazia_desde = None
        rejeicao_em = None
        aguardando_pdf[0] = False

        def _processar_pdf(conteudo):
            nonlocal verificando_pdf, prazo_download
            if verificando_pdf and codigo:
                verificando_pdf = False
                prazo_download = None
                try:
                    uc_pdf, comp_pdf, _venc_pdf = ler_pdf(conteudo)
                except Falha:
                    log("pdf_descartado_invalido", destino=destino)
                    informar("PDF baixado não pôde ser validado. Verificando próxima fatura em aberto…")
                    return None
                if uc_pdf == codigo and (not alvos_ref_atual or comp_pdf in alvos_ref_atual):
                    log("pdf_conferido_ok", destino=destino, uc_pdf=uc_pdf, comp_pdf=comp_pdf)
                    if outras_abertas_out is not None and outras_abertas_aviso:
                        outras_abertas_out.extend(outras_abertas_aviso)
                    return receber(conteudo, comp_pdf, vencidas_aviso)
                salvo_outro = None
                if ao_descartar_outra_uc and (not alvos_ref_atual or comp_pdf in alvos_ref_atual):
                    with suppress(Falha, OSError):
                        salvo_outro = ao_descartar_outra_uc(conteudo)
                if salvo_outro:
                    outras_ucs_salvas.append((uc_pdf, comp_pdf, salvo_outro))
                    log("pdf_outra_uc_salvo", destino=destino, uc_pdf=uc_pdf, comp_pdf=comp_pdf, arquivo=salvo_outro)
                    informar(f"PDF da UC {uc_pdf} ({formatar_ref_br(comp_pdf)}) salvo na pasta do condomínio. Checando próxima fatura…")
                else:
                    log("pdf_descartado_outra_uc", destino=destino, uc_pdf=uc_pdf, comp_pdf=comp_pdf)
                    informar(f"PDF conferido pertence à UC {uc_pdf} ({formatar_ref_br(comp_pdf)}). Descartando e checando próxima fatura…")
                return None
            if outras_abertas_out is not None and outras_abertas_aviso:
                outras_abertas_out.extend(outras_abertas_aviso)
            return receber(conteudo, ref_baixada, vencidas_aviso)

        while not interrompido():
            if pagina.is_closed():
                raise Falha("A aba da Light foi fechada.")
            if mostrar is not None and mostrar.is_set():
                mostrar.clear()
                definir_estado_janela(pagina.context, pagina, "normal")
                with suppress(Error):
                    pagina.bring_to_front()
            agora = monotonic()
            if downloads:
                download = downloads.pop(0)
                aguardando_pdf[0] = False
                if not url_light_segura(download.url.removeprefix("blob:")):
                    informar("Download de outra origem. Use Baixar na Light ou importe o PDF.")
                    continue
                try:
                    with download.path().open("rb") as arquivo:
                        conteudo = arquivo.read(MAX_PDF + 1)
                except (Error, OSError):
                    raise Falha("A Light não concluiu o download.") from None
                if not interrompido():
                    log("pdf_download_recebido", destino=destino, referencia_baixada=ref_baixada)
                    salvo = _processar_pdf(conteudo)
                    if salvo is not None:
                        return salvo
                    continue
                break
            if pdfs_http:
                conteudo = pdfs_http.pop(0)
                aguardando_pdf[0] = False
                if not interrompido():
                    salvo = _processar_pdf(conteudo)
                    if salvo is not None:
                        return salvo
                    continue
                break
            if prazo_download and agora >= prazo_download:
                aguardando_pdf[0] = False
                raise Falha("A Light mostrou a fatura, mas não entregou o PDF no prazo.")
            if prazo_resposta and agora >= prazo_resposta:
                motivo_ia = None
                if ia_chave and not pagina_oficial(pagina, "login"):
                    with suppress(Exception):
                        texto_tela = pagina.inner_text("body", timeout=1500)
                        analise = interpretar_tela_portal(ia_chave, texto_tela, contexto=destino)
                        if analise:
                            log("ia_diagnostico", categoria=analise["categoria"], resumo=analise["resumo"])
                            motivo_ia = analise["resumo"]
                raise Falha(motivo_ia or "A Light não confirmou o resultado da consulta.")
            if agora >= prazo_intervencao and not prazo_download:
                raise Falha("A consulta não foi concluída no prazo.")
            if enviado and aviso_acesso_rapido(pagina):
                rejeicao_em = rejeicao_em or agora
                if agora - rejeicao_em >= 1:
                    raise Falha("A segunda via exibiu um aviso e não apresentou a consulta.")
            else:
                rejeicao_em = None

            if not prazo_download:
                if esta_carregando(pagina):
                    pagina.wait_for_timeout(800)
                    continue

                if (
                    destino == "login"
                    and tentativas_empresa_inicial < 4
                    and (tentativas_empresa_inicial == 0 or agora - empresa_inicial_em >= 6.0)
                    and not interrompido()
                ):
                    clicou_empresa = False
                    try:
                        clicou_empresa = selecionar_empresa_inicial(
                            pagina, dados.get("cnpj"), interrompido, nome=nome_cliente
                        )
                    except Error:
                        pass
                    if clicou_empresa:
                        tentativas_empresa_inicial += 1
                        empresa_inicial_em = monotonic()
                        log("empresa_inicial_selecionada", tentativa=tentativas_empresa_inicial)
                        if tentativas_empresa_inicial == 1:
                            prazo_intervencao = max(prazo_intervencao, monotonic() + 180)
                        informar("Empresa inicial selecionada. Aguardando a Light carregar a área autenticada…")
                        pagina.wait_for_timeout(2000)
                        continue

                if tem_captcha(pagina):
                    if not captcha_avisado:
                        captcha_avisado = True
                        log("captcha_detectado", destino=destino, caminho=urlparse(pagina.url).path)
                        definir_estado_janela(pagina.context, pagina, "normal")
                        informar("CAPTCHA detectado na Light. Resolva o desafio no Edge para continuar.")
                        with suppress(Error):
                            pagina.bring_to_front()
                    pagina.wait_for_timeout(400)
                    continue
                captcha_avisado = False

                if destino == "login" and erro_login(pagina):
                    log("erro_login", caminho=urlparse(pagina.url).path)
                    raise Falha("A Light recusou o usuário ou a senha informados.")

                fechar_campanha(pagina)

            if codigo and referencia and not prazo_download:
                try:
                    resultado = ler_resultado(pagina)
                except Error:
                    resultado = None
                confere = resultado and uc_corresponde(codigo, resultado.uc, aceitar_padding)
                if destino == "login" and nome_cliente and not confere and not tentativa_vinculo and portal_light(pagina):
                    # Se o cabeçalho da Central já exibe exatamente este condomínio (ex.: 2ª UC do mesmo condomínio), não precisa reabrir Clientes vinculados.
                    if pagina.locator(RESULTADO).count() == 1 and cliente_ativo_no_cabecalho(pagina, nome_cliente):
                        tentativa_vinculo = True
                        vinculo_confirmado = True
                        vinculo_em = monotonic()
                        log("cliente_ja_ativo_na_central")
                        continue
                    menu = clientes_vinculados(pagina)
                    disponivel = False
                    if menu.count() == 1:
                        try:
                            menu.click(timeout=1200, trial=True)
                            disponivel = True
                        except Error:
                            if ia_chave and not ia_bloqueio_tentada and not pagina_oficial(pagina, "login"):
                                ia_bloqueio_tentada = True
                                with suppress(Exception):
                                    png = pagina.screenshot(type="png")
                                    res_ia = analisar_bloqueio_tela(ia_chave, png, _botoes_visiveis(pagina), "menu_clientes_vinculados")
                                    if res_ia and _executar_acao_ia(pagina, res_ia["acao"], res_ia["texto"]):
                                        log("ia_bloqueio_fechado", acao=res_ia["acao"], motivo=res_ia["motivo"])
                                        continue
                    if disponivel and not interrompido():
                        tentativa_vinculo = True
                        informar("Procurando o condomínio em Clientes vinculados…")
                        try:
                            trocou_cliente = localizar_cliente(
                                pagina, interrompido, nome_cliente, dados.get("cnpj"),
                                log=log, ia_chave=ia_chave, cpf=dados.get("cpf", ""),
                            )
                        except Error as exc:
                            log("clientes_erro", detalhe=str(exc).splitlines()[0][:140])
                            trocou_cliente = False
                        if trocou_cliente:
                            vinculo_confirmado = True
                            vinculo_em = monotonic()
                            log("cliente_vinculado_selecionado")
                            prazo_intervencao = max(prazo_intervencao, monotonic() + 120)
                            informar("Condomínio selecionado. Aguardando a Light carregar as faturas…")
                        else:
                            log("cliente_vinculado_ambiguo")
                            if mostrar is not None:
                                raise Falha("Condomínio não localizado em Clientes vinculados.")
                            informar("O Sinai não confirmou um vínculo único. Selecione o condomínio no Edge.")
                        resultado_anterior = None
                        continue
                if not resultado and not tentativa_troca_uc and not interrompido():
                    pode_trocar_uc = (destino != "login") or vinculo_confirmado or (not nome_cliente)
                    if pode_trocar_uc and pagina.locator(RESULTADO).count() == 1:
                        bruto_atual = None
                        with suppress(Error):
                            bruto_atual = inspecionar_resultado(pagina)
                        if bruto_atual and not (bruto_atual.get("uc") or "").strip():
                            if uc_vazia_desde is None:
                                uc_vazia_desde = agora
                            elif agora - uc_vazia_desde >= 6:
                                tentativa_troca_uc = True
                                informar("Selecionando a UC na Central da Light…")
                                troca_uc = selecionar_uc_na_central(pagina, codigo, aceitar_padding, interrompido)
                                if troca_uc in ("selecionada", "ja_ativa", "em_dia_confirmado"):
                                    if troca_uc == "selecionada":
                                        usou_filtro_uc = True
                                        log("uc_trocada_na_central")
                                    elif troca_uc == "em_dia_confirmado":
                                        log("uc_confirmada_em_dia_sem_faturas")
                                    resultado_anterior = None
                                    uc_vazia_desde = None
                                    continue
                                if troca_uc == "ausente":
                                    log("uc_ausente_no_condominio")
                                    raise Falha("A UC cadastrada não apareceu entre as instalações deste condomínio na Light.")
                        else:
                            uc_vazia_desde = None
                else:
                    uc_vazia_desde = None
                if vinculo_confirmado and not resultado and vinculo_em is not None and agora - vinculo_em >= 18 and not interrompido():
                    if ia_chave and not ia_central_tentada and not pagina_oficial(pagina, "login"):
                        ia_central_tentada = True
                        with suppress(Exception):
                            png = pagina.screenshot(type="png")
                            diag_vis = inspecionar_tela_visual(ia_chave, png, _botoes_visiveis(pagina), "central_faturas")
                            if diag_vis:
                                log("ia_visao_central", estado=diag_vis["estado"], motivo=diag_vis["motivo"])
                                if diag_vis["estado"] == "bloqueado" and _executar_acao_ia(pagina, diag_vis["acao"], diag_vis["texto"]):
                                    vinculo_em = monotonic()
                                    continue
                                if diag_vis["estado"] == "carregando":
                                    vinculo_em = monotonic() - 6
                                    continue
                                if diag_vis["estado"] == "erro":
                                    raise Falha(diag_vis["motivo"] or "A Light exibiu um erro na Central de Faturas.")
                    if mostrar is not None and agora - vinculo_em >= 35:
                        raise Falha("A Central de Faturas não exibiu os dados deste condomínio no prazo.")
                if resultado != resultado_anterior:
                    resultado_anterior, observado_em = resultado, agora
                if resultado and agora - observado_em >= 1 and not interrompido():
                    alvos_ref = janela_referencias(referencia, janela_meses)
                    alvos_ref_atual = alvos_ref
                    vinculados = set(meses_ja_vinculados or ())
                    # Prioriza sempre baixar e validar o PDF quando há fatura(s) em aberto na referência
                    # alvo — evita pesquisar a UC no campo da Light (que gera falso positivo "Em dia").
                    # Quando janela_meses=True, uma referência vizinha (ex.: Ref 12/2026 ao buscar 01/2027)
                    # só é aceita se o vencimento dela cair no mês solicitado (ex.: Venc 05/01/2027) e ainda
                    # não estiver vinculada/anexada no Superlógica.
                    def _cartao_elegivel(idx, ref):
                        if ref not in alvos_ref or idx in indices_testados:
                            return False
                        if ref == referencia:
                            return True
                        venc_mes = resultado.vencimentos[idx] if idx < len(resultado.vencimentos) else ""
                        if venc_mes and venc_mes != referencia:
                            return False
                        mes_chave = venc_mes or ref
                        if mes_chave in vinculados or (not venc_mes and ref in vinculados):
                            return False
                        return True

                    candidatos_idx = sorted(
                        [
                            (idx, ref)
                            for idx, ref in enumerate(resultado.referencias)
                            if _cartao_elegivel(idx, ref)
                        ],
                        key=lambda par: alvos_ref.index(par[1]),
                    )
                    ref_escolhida = candidatos_idx[0][1] if candidatos_idx else None
                    tem_fatura_para_conferir = (not resultado.em_dia) and bool(candidatos_idx)
                    uc_vazia_com_fatura = (not resultado.uc) and tem_fatura_para_conferir
                    pode_trocar_uc = (destino != "login") or vinculo_confirmado or (not nome_cliente)
                    if not confere and not tem_fatura_para_conferir and not indices_testados and not tentativa_troca_uc and pode_trocar_uc:
                        tentativa_troca_uc = True
                        informar("Selecionando a UC correta na Central da Light…")
                        troca_uc = selecionar_uc_na_central(pagina, codigo, aceitar_padding, interrompido)
                        if troca_uc in ("selecionada", "ja_ativa", "em_dia_confirmado"):
                            if troca_uc == "selecionada":
                                usou_filtro_uc = True
                                log("uc_trocada_na_central")
                            elif troca_uc == "em_dia_confirmado":
                                log("uc_confirmada_em_dia_sem_faturas")
                            resultado_anterior = None
                            continue
                        if troca_uc == "ausente":
                            log("uc_ausente_no_condominio")
                            raise Falha("A UC cadastrada não apareceu entre as instalações deste condomínio na Light.")
                    if confere or tem_fatura_para_conferir or indices_testados:
                        if resultado.em_dia:
                            if usou_filtro_uc:
                                log("em_dia_bloqueado_pos_filtro", destino=destino)
                                raise Falha("O portal da Light exibiu 'Em dia' após pesquisa por UC (falso positivo conhecido do portal). Confira sem usar o filtro.")
                            if agora - observado_em < 2.5:
                                pagina.wait_for_timeout(500)
                                continue
                            log("uc_em_dia")
                            raise EmDia(resultado.uc)
                        vencidas_aviso = resultado.vencidas
                        if resultado.vencidas:
                            aviso_venc = ", ".join(formatar_ref_br(r) for r in resultado.vencidas)
                            informar(f"Atenção: há fatura(s) vencida(s) ({aviso_venc}). Buscando referência solicitada…")
                        if not candidatos_idx:
                            if indices_testados:
                                log("pdfs_conferidos_sem_uc_alvo", testados=len(indices_testados))
                                if outras_ucs_salvas:
                                    resumo = ", ".join(
                                        f"UC {u} ({formatar_ref_br(c)})" for u, c, _ in outras_ucs_salvas
                                    )
                                    raise Falha(
                                        f"Sem fatura em aberto para esta UC. Salva(s) na pasta outra(s) UC(s) deste condomínio: {resumo}."
                                    )
                                raise Falha("As faturas em aberto exibidas na Light pertencem a outra UC deste condomínio (conferido via PDF).")
                            abertas_txt = "; ".join(resultado.detalhes) if resultado.detalhes else ", ".join(formatar_ref_br(r) for r in resultado.referencias)
                            alvo_txt = (
                                f"{formatar_ref_br(referencia)} (ou com vencimento em {formatar_ref_br(referencia)})"
                                if janela_meses else formatar_ref_br(referencia)
                            )
                            raise Falha(f"Fatura de {alvo_txt} não está em aberto. Em aberto na Light: {abertas_txt}.")
                        idx_alvo, ref_escolhida = candidatos_idx[0]
                        botoes = pagina.locator(RESULTADO).locator(BAIXAR)
                        if botoes.count() == resultado.abertas:
                            alvo = botoes.nth(idx_alvo)
                            alvo.click(timeout=5000, trial=True)
                            if not interrompido() and ler_resultado(pagina) == resultado:
                                pdfs_http.clear()
                                aguardando_pdf[0] = True
                                ref_baixada = ref_escolhida
                                outras_abertas_aviso = tuple(
                                    (
                                        resultado.detalhes[i]
                                        if i < len(resultado.detalhes)
                                        else formatar_ref_br(r)
                                    )
                                    for i, r in enumerate(resultado.referencias)
                                    if i != idx_alvo
                                )
                                indices_testados.add(idx_alvo)
                                verificando_pdf = (
                                    not confere
                                    or len(candidatos_idx) > 1
                                    or resultado.referencias.count(ref_escolhida) > 1
                                )
                                alvo.click(timeout=5000, no_wait_after=True)
                                log(
                                    "baixar_clicado",
                                    referencia=ref_escolhida,
                                    uc_no_campo=bool(resultado.uc),
                                    conferencia_pdf=verificando_pdf,
                                )
                                informar(
                                    f"Fatura {formatar_ref_br(ref_escolhida)} localizada. "
                                    + ("Baixando PDF para conferir UC e referência…" if verificando_pdf else "Aguardando o PDF para validar e arquivar…")
                                )
                                prazo_download = monotonic() + 45
                    elif enviado:
                        raise Falha("A segunda via mostrou outra UC.")
            pagina.wait_for_timeout(700)
        return None

    historico = []
    origem = nullcontext(sessao_compartilhada) if sessao_compartilhada is not None else abrir_edge(perfil, headless=headless)
    with origem as sessao:
        if not sessao.pages:
            raise Falha("A janela da Light foi fechada.")
        pagina = sessao.pages[0]
        sessao.on("page", observar)
        observar(pagina)
        def _fechar_abas_extras():
            for aba in list(sessao.pages[1:]):
                if aba.is_closed():
                    continue
                with suppress(Exception):
                    aba.evaluate("() => window.close()", timeout=1000)

        try:
            for destino in caminhos:
                if cancelar.is_set():
                    break
                if trocar is not None:
                    trocar.clear()
                downloads.clear()
                pdfs_http.clear()
                aguardando_pdf[0] = False
                _fechar_abas_extras()
                tem_outra = destino != caminhos[-1]
                if rota:
                    rota(destino, tem_outra)
                try:
                    resultado = consultar(pagina, destino)
                    if resultado is not None:
                        return resultado
                except (Falha, Error) as exc:
                    msg = str(exc) if isinstance(exc, Falha) else "O portal não concluiu esta etapa."
                    log("falha_rota", destino=destino, motivo=msg)
                    nome_rota = ("login" if destino == "login" else
                                 "segunda via por CPF" if destino == "segunda_via_cpf" or not dados.get("cnpj")
                                 else "segunda via por CNPJ")
                    historico.append(f"{nome_rota} — {msg}")
                    if not tem_outra or entrada != "automatico" or pagina.is_closed():
                        raise Falha(" | ".join(historico)) from None
                    informar(f"{msg} Tentando outro acesso na mesma aba…")
            if cancelar.is_set():
                raise Falha("Captura cancelada.")
            raise Falha(" | ".join(historico) or "A consulta não foi concluída.")
        finally:
            sessao.remove_listener("page", observar)
            for aba in observadas:
                with suppress(Error):
                    aba.remove_listener("download", receber_download)
                with suppress(Error):
                    aba.remove_listener("response", receber_resposta)
            _fechar_abas_extras()
