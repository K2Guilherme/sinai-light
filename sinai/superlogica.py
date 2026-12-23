"""Leitura do Superlógica Condomínios. Somente GET, sem guardar respostas brutas."""
from calendar import monthrange
from datetime import date, datetime
from threading import Event
import re
import unicodedata

import httpx


def cliente(tokens, transporte=None):
    return httpx.Client(
        base_url="https://api.superlogica.net/v2/condor/",
        headers={"app_token": tokens["app_token"], "access_token": tokens["access_token"],
                 "Content-Type": "application/json", "Accept": "application/json"},
        timeout=35, follow_redirects=False, transport=transporte, trust_env=False,
    )


class Falha(Exception):
    """Mensagem segura para a tela, sem conteúdo das respostas."""


def normalizar(valor):
    return unicodedata.normalize("NFKD", str(valor)).encode("ascii", "ignore").decode().lower()


def codigo(original):
    if not re.fullmatch(r"[0-9.\- /]+", original):
        raise Falha("Use apenas números e separadores no código.")
    uc = re.sub(r"\D", "", original)
    if not 5 <= len(uc) <= 15 or not int(uc):
        raise Falha("Confira o código. São aceitos de 5 a 15 dígitos.")
    return uc


def mes(data, diferenca=0):
    indice = data.year * 12 + data.month - 1 + diferenca
    ano, m = divmod(indice, 12)
    return f"{ano:04d}-{m+1:02d}"


def alvos(ultima, hoje):
    if ultima:
        return [mes(date.fromisoformat(ultima + "-01"), 1)]
    return [mes(hoje, n) for n in (-1, 0, 1)]


def data_api(valor):
    valor = str(valor).strip().split("T")[0].split(" ")[0]
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%Y", "%Y-%m"):
        try:
            return datetime.strptime(valor, fmt).date()
        except ValueError:
            pass
    return None


def campos(obj, ignorar=()):
    if isinstance(obj, dict):
        for chave, valor in obj.items():
            chave_norm = normalizar(chave)
            if ignorar and chave_norm in ignorar:
                continue
            if isinstance(valor, (list, dict)):
                yield from campos(valor, ignorar)
            elif valor is not None:
                yield chave_norm, str(valor).strip()
    elif isinstance(obj, list):
        for item in obj:
            yield from campos(item, ignorar)


ROTULO = r"(?:\bu\.?\s*c\b|\bunidad[e]?\s+consumidora\b|\binstalacao\b|\bcod(?:igo)?\.?\s*(?:do\s+)?cliente\b)"
NUMERO = r"([0-9](?:[.\-]?[0-9]){4,14})(?![0-9]|[.\-/][0-9])"
PADRAO = re.compile(ROTULO + r"\s*(?:light\s*)?(?:n[.o]*\s*)?[:=#\-]*\s*" + NUMERO)
PADRAO_UC_EXPLICITO = re.compile(r"(?:\bu\.?\s*c\.?\b|\bunidad[e]?\s+consumidora\b)\s*(?:light\s*)?(?:n[.o]*\s*)?[:=#\-]*\s*" + NUMERO)
LIGHT = re.compile(r"\blight\b|60\.?444\.?437/?0001-?46\b")
CHAVES_IGNORAR_IDENTIFICACAO = frozenset({"arquivos", "anexos", "comprovantes"})
RE_CHAVE_ANEXO_META = re.compile(r"(?:_arq\d*|_darq|_eti\d*)$|^(?:st_nome_arq|st_nomeabreviadoetiqueta)")
CHAVES_FORNECEDOR = frozenset({
    "st_nome_con", "st_nomerecebedor_fav", "st_nome_fav", "st_fantasia_fav",
    "st_razaosocial_con", "fornecedor", "favorecido",
})
CHAVES_CONTA = frozenset({"st_descricao_cont", "conta"})
OUTRA_CONCESSIONARIA = re.compile(
    r"\b(?:aguas\s+do\s+rio|cedae|prolagos|igua\s+saneamento|naturgy|ceg\b|comgas|sabesp|copasa)\b"
)
ENERGIA_FORTE = re.compile(
    r"\b(?:energia\s+eletrica|conta\s+de\s+luz|fatura\s+de\s+energia|consumo\s+de\s+energia)\b"
)
FALSO_ENERGIA = re.compile(
    r"\b(?:obras?|eletricista|manutencao|reforma|material\s+eletrico|gerador|"
    r"fotovoltaic\w*|energia\s+solar|nobreak|bomba[s]?\s+d[' ]?agua|elevador|"
    r"portao|interfone|cftv|agua[\s\-]+esgoto|esgoto)\b"
)
CNPJ_LIGHT = "60444437000146"
CNPJS_IGNORAR = frozenset({CNPJ_LIGHT, "29970738000163"})
PADRAO_CNPJ_DESC = re.compile(r"\bcnpj\s*[:=#\-.\s]*(\d{2}\.?\d{3}\.?\d{3}\s*/\s*\d{4}-?\d{2}|\d{14})(?!\d)", re.I)
PADRAO_CPF_DESC = re.compile(r"\bcpf\s*[:=#\-.\s]*(?:cpf\s*[:=#\-.\s]*)?(\d{3}\.?\d{3}\.?\d{3}-?\d{2}|\d{11})(?!\d)", re.I)
PADRAO_CEP_DESC = re.compile(r"\bcep\s*[:=#\-.\s]*(\d{2}\.?\d{3}-?\d{3}|\d{8})(?!\d)", re.I)
PADRAO_SENHA_DESC = re.compile(r"\bsenha\s*[:=#\-.\s]\s*([^\s/|;,]{3,64})", re.I)


def extrair_acesso_despesa(obj):
    cnpj = cpf = cep = senha = ""
    for k, v in campos(obj):
        if not re.search("compl|observ|descr|histor", k):
            continue
        t = normalizar(v)
        if not cnpj:
            for m in PADRAO_CNPJ_DESC.findall(t):
                dig = re.sub(r"\D", "", m)
                if len(dig) == 14 and dig not in CNPJS_IGNORAR and len(set(dig)) > 1:
                    cnpj = dig
                    break
        if not cpf:
            for m in PADRAO_CPF_DESC.findall(t):
                dig = re.sub(r"\D", "", m)
                if len(dig) == 11 and len(set(dig)) > 1:
                    cpf = dig
                    break
        if not cep:
            for m in PADRAO_CEP_DESC.findall(t):
                dig = re.sub(r"\D", "", m)
                if len(dig) == 8 and len(set(dig)) > 1:
                    cep = dig
                    break
        if not senha:
            ms = PADRAO_SENHA_DESC.search(v)
            if ms:
                cand = ms[1].strip()
                if cand and cand.isprintable():
                    senha = cand
    return {"cnpj": cnpj, "cpf": cpf, "cep": cep, "senha": senha}


def identificar(obj, cadastro=False):
    dados = list(campos(obj, ignorar=CHAVES_IGNORAR_IDENTIFICACAO))
    texto = " | ".join(
        normalizar(v) for k, v in dados
        if not RE_CHAVE_ANEXO_META.search(k)
        and re.search("nome|fornec|descr|compl|observ|favorec|histor|cnpj|benefic|energia|light|documento|razao", k)
    )
    if not cadastro:
        texto_fornecedor = " | ".join(normalizar(v) for k, v in dados if k in CHAVES_FORNECEDOR)
        if OUTRA_CONCESSIONARIA.search(texto_fornecedor) and not LIGHT.search(texto_fornecedor):
            return False, False, {}
        texto_conta = " | ".join(normalizar(v) for k, v in dados if k in CHAVES_CONTA)
    else:
        texto_conta = ""
    eh_light = bool(LIGHT.search(texto) or any("light" in k for k, _ in dados))
    energia = bool(re.search(r"\benergia\b|eletricidade", texto))
    if not cadastro and not eh_light and energia:
        if (
            FALSO_ENERGIA.search(texto)
            and not ENERGIA_FORTE.search(texto)
            and not ENERGIA_FORTE.search(texto_conta)
        ):
            energia = False
    encontrados = {}
    explicitos_uc = {}
    if eh_light:
        for chave, valor in dados:
            nome = chave.replace("_", " ")
            t = normalizar(valor)
            if cadastro and "light" not in nome and not LIGHT.search(t):
                continue
            candidatos = []
            candidatos_uc = []
            if re.search(ROTULO, nome) or ("light" in nome and not re.search("cpf|cnpj|cep|senha|telefone|medidor", nome)):
                candidatos.append(valor)
            if re.search("compl|observ|descr|histor|energia|light|nome|fornec|documento", chave):
                for linha in t.splitlines():
                    if cadastro and "light" not in nome and not LIGHT.search(linha):
                        continue
                    candidatos_uc.extend(PADRAO_UC_EXPLICITO.findall(linha))
                    candidatos.extend(PADRAO.findall(linha))
            for bruto in candidatos_uc:
                try:
                    explicitos_uc[codigo(bruto)] = bruto
                except Falha:
                    continue
            for bruto in candidatos:
                try:
                    encontrados[codigo(bruto)] = bruto
                except Falha:
                    continue
    return eh_light, energia, (explicitos_uc if explicitos_uc else encontrados)


MESES_PT = {
    "jan": 1, "janeiro": 1, "fev": 2, "fevereiro": 2, "mar": 3, "marco": 3,
    "abr": 4, "abril": 4, "mai": 5, "maio": 5, "jun": 6, "junho": 6,
    "jul": 7, "julho": 7, "ago": 8, "agosto": 8, "set": 9, "setembro": 9,
    "out": 10, "outubro": 10, "nov": 11, "novembro": 11, "dez": 12, "dezembro": 12,
}
PADRAO_REF_EXTENSO = re.compile(
    r"(?:(?<!\d)(\d{1,2})\s*(?:de\s+|[/.\-\s]))?"
    r"\b(janeiro|jan|fevereiro|fev|marco|mar|abril|abr|maio|mai|junho|jun|"
    r"julho|jul|agosto|ago|setembro|set|outubro|out|novembro|nov|dezembro|dez)\b"
    r"(?:\s*(?:de|[/.\-\s])\s*)+((?:19|20)\d{2}|\d{2})(?!\d)"
)
PADRAO_SITUACAO_PAGA = re.compile(r"\b(?:liquid\w*|pag[ao]s?|baixad\w*)\b")
PADRAO_SITUACAO_ABERTA = re.compile(r"\b(?:cancel\w*|estorn\w*|abert\w*|pendent\w*|a\s+pagar)\b")
PADRAO_PEDIR_SINDICO = re.compile(
    r"\b(?:pedir|solicitar|retirar|cobrar|pegar|tratar)\b.{0,35}\bsindic[oa]\b"
    r"|\bsindic[oa]\b.{0,35}\b(?:envia|manda|entrega|paga|retira|fatura|conta|boleto|light)\b",
    re.I,
)


def detectar_pedir_sindico(obj):
    for k, v in campos(obj):
        if re.search("obs|compl|descr|histor|nota|info", k):
            for linha in normalizar(v).splitlines():
                if "sindico" in linha and PADRAO_PEDIR_SINDICO.search(linha):
                    return linha.strip()[:120]
    return ""


def extrair_competencias_texto(texto):
    t = normalizar(texto)
    encontradas = set()
    for m in re.findall(r"\b(?:ref(?:erencia)?|competencia)[.: ]+(\d{1,2}[/-](?:19|20)\d{2})\b", t):
        dt = data_api(m.replace("-", "/"))
        if dt:
            encontradas.add(mes(dt))
    for dia, mes_nome, ano in PADRAO_REF_EXTENSO.findall(t):
        if dia:
            continue
        ano_num = int(ano)
        if len(ano) == 2:
            ano_num = 2000 + ano_num if ano_num <= 79 else 1900 + ano_num
        encontradas.add(f"{ano_num:04d}-{MESES_PT[mes_nome]:02d}")
    return encontradas


def anexo(obj):
    sinais = set()
    ignorar = ("numerodocumento", "notafiscal", "tipodocumento", "st_documento_des")
    for chave, v in obj.items():
        cl = chave.lower()
        if any(t in cl for t in ignorar):
            continue
        eh_padrao = bool(re.fullmatch(r"(?:(?:fl|nm|qt|qtd|id|st)_)?(?:tem_?)?(?:anexos?|arquivos?|comprovantes?)(?:_(?:des|pdes|arq))?", cl))
        eh_url_arq = any(t in cl for t in ("anexo", "arquivo", "comprovante")) and any(t in cl for t in ("url", "link", "caminho", "nome"))
        if not (eh_padrao or eh_url_arq):
            continue
        if v is None:
            continue
        if isinstance(v, (dict, list)):
            sinais.add(bool(v))
        elif str(v).strip().lower() in ("0", "false", "nao", "não", "n", "[]", "sem", "null", "none", ""):
            sinais.add(False)
        elif str(v).strip().lower() in ("true", "sim", "s", "com") or re.fullmatch(r"[1-9]\d*", str(v)):
            sinais.add(True)
        elif eh_url_arq and str(v).strip():
            sinais.add(True)
    return True if True in sinais else False if False in sinais else None


def despesa(obj, cid):
    light, energia, codigos = identificar(obj)
    if not (light or energia):
        return None
    if str(obj.get("id_condominio_cond", cid)) != cid:
        raise Falha("Despesa retornada para outro condomínio. Sincronização interrompida.")
    venc = data_api(obj.get("dt_vencimento_pdes") or obj.get("dt_vencimento_des") or obj.get("vencimento"))
    did = str(obj.get("id_despesa_des") or obj.get("id") or "")
    if not venc or not did:
        raise Falha("Confira o formato da API. Despesa sem ID ou vencimento reconhecível.")
    motivo = ""
    if not light:
        motivo = "Energia sem fornecedor Light confirmado"
    elif not codigos:
        motivo = "Light sem código identificado"
    elif len(codigos) > 1:
        motivo = "Mais de um código na despesa"
    uc = next(iter(codigos)) if not motivo else None
    ref = data_api(obj.get("dt_competencia_des") or obj.get("dt_competencia_pdes") or obj.get("competencia"))
    competencia = mes(ref) if ref else None
    if not competencia:
        refs = set()
        for k, v in campos(obj):
            if re.search("compl|observ|descr|histor|referencia", k):
                refs.update(extrair_competencias_texto(v))
        if len(refs) == 1:
            competencia = refs.pop()
    flag = obj.get("fl_liquidado_pdes")
    if flag is not None:
        paga = str(flag).lower() in ("1", "true", "s", "sim")
    else:
        dt_liq = data_api(obj.get("dt_liquidacao_pdes") or obj.get("dt_liquidacao_des"))
        sit = normalizar(obj.get("st_status_des") or obj.get("situacao") or obj.get("status") or "")
        paga = (bool(dt_liq) or bool(PADRAO_SITUACAO_PAGA.search(sit))) and not bool(PADRAO_SITUACAO_ABERTA.search(sit))
    return dict(id_condominio=cid, id_despesa=did, parcela=str(obj.get("id_parcela_pdes") or "0"),
                codigo=uc, original=codigos.get(uc), competencia=competencia,
                paga=paga, vencimento=venc.isoformat(), anexo=anexo(obj), motivo=motivo,
                pedir_sindico=detectar_pedir_sindico(obj),
                acesso_light=extrair_acesso_despesa(obj))


def consultar(client, recurso, params):
    try:
        resp = client.get(recurso, params=params)
    except httpx.TimeoutException:
        raise Falha(f"Tempo esgotado em {recurso}. Tente novamente.") from None
    except httpx.ConnectError as exc:
        if "CERTIFICATE_VERIFY_FAILED" in str(exc):
            raise Falha("Não foi possível validar o certificado HTTPS da Superlógica.") from None
        raise Falha("Não foi possível conectar a api.superlogica.net. Confira a rede.") from None
    except httpx.HTTPError:
        raise Falha(f"Falha de comunicação com a Superlógica em {recurso}.") from None

    status = resp.status_code
    if status == 401:
        # O gateway pode indicar o cabeçalho recusado. Nunca repassar seu texto à tela.
        detalhe = resp.content[:1024].lower()
        if b"app_token" in detalhe and b"access_token" not in detalhe:
            raise Falha("App Token recusado (HTTP 401). Confira o aplicativo na licença de Condomínios.")
        alvo = "Access Token recusado" if b"access_token" in detalhe else "Autenticação recusada"
        raise Falha(f"{alvo} (HTTP 401). Confira o par de tokens e use um Access Token no formato atual.")
    if status == 403:
        raise Falha(f"Acesso negado em {recurso} (HTTP 403). Confira as permissões de leitura e o IP autorizado.")
    if status == 429:
        raise Falha("Limite de consultas da Superlógica atingido (HTTP 429). Aguarde e tente novamente.")
    if status != 200:
        raise Falha(f"Superlógica retornou HTTP {status} em {recurso}.")
    try:
        dados = resp.json()
    except ValueError:
        raise Falha(f"Superlógica não retornou JSON válido em {recurso}.") from None
    if isinstance(dados, dict):
        dados = {k.lower(): v for k, v in dados.items()}
        if dados.get("error") or dados.get("erro") or dados.get("success") is False:
            raise Falha(f"A Superlógica recusou a consulta em {recurso}. Confira as permissões.")
        if "id_condominio_cond" in dados or "id_despesa_des" in dados:
            dados = [dados]
        else:
            dados = dados.get("data", dados.get("dados"))
    if not isinstance(dados, list):
        raise Falha(f"Formato inesperado em {recurso}. Cache anterior preservado.")
    return dados


def paginas(client, recurso, params, cancelar, tamanho=50):
    vistos = set()
    for numero in range(1, 10001):
        if cancelar.is_set():
            raise Falha("Sincronização cancelada. Dados anteriores preservados.")
        dados = consultar(client, recurso, {**params, "itensPorPagina": tamanho, "pagina": numero})
        if not dados:
            return
        lote = set()
        for linha in dados:
            if not isinstance(linha, dict):
                raise Falha("Registro inválido na API.")
            obj = {k.lower(): v for k, v in linha.items()}
            if recurso.startswith("condominios"):
                chave = (str(obj.get("id_condominio_cond") or obj.get("id") or ""),)
            else:
                chave = (str(obj.get("id_despesa_des") or obj.get("id") or ""), str(obj.get("id_parcela_pdes") or "0"))
            if not chave[0]:
                raise Falha(f"Resposta sem identificador em {recurso}. Confira as permissões.")
            lote.add(chave)
            if chave not in vistos:
                yield obj
        if not lote - vistos:
            raise Falha(f"Página repetida em {recurso}. Cache anterior preservado.")
        vistos.update(lote)
    raise Falha("Limite de segurança de páginas atingido sem resposta vazia.")


def condominios(client, cancelar, tamanho=50):
    params = dict(id=-1, somenteCondominiosAtivos=1, ignorarCondominioModelo=1, apenasColunasPrincipais=0)
    for obj in paginas(client, "condominios/get", params, cancelar, tamanho):
        cid = str(obj.get("id_condominio_cond") or obj["id"])
        nome = str(obj.get("st_nome_cond") or obj.get("nome") or "").strip()
        if not cid.isdecimal() or not nome:
            raise Falha("Condomínio sem nome ou ID numérico reconhecível.")
        yield cid, nome, obj


def dados_cadastrais(obj):
    def digitos(*campos, tamanho):
        for campo in campos:
            bruto = str(obj.get(campo) or "").strip()
            if re.fullmatch(r"[0-9./ -]+", bruto):
                valor = re.sub(r"[^0-9]", "", bruto)
                if len(valor) == tamanho and len(set(valor)) > 1:
                    if tamanho == 14 and valor in CNPJS_IGNORAR:
                        continue
                    return valor
        return ""

    return {
        "cnpj": digitos("st_cnpj_cond", "cnpj", "st_cpf_cond", "cpf", tamanho=14),
        "cpf": digitos("st_cpf_cond", "cpf", tamanho=11),
        "cep": digitos("st_cep_cond", "cep", tamanho=8),
    }


def cadastro_condominio(client, cid):
    linhas = consultar(client, "condominios/get", {"id": cid, "apenasColunasPrincipais": 0})
    for linha in linhas:
        if isinstance(linha, dict):
            obj = {k.lower(): v for k, v in linha.items()}
            if str(obj.get("id_condominio_cond") or obj.get("id")) == cid:
                return dados_cadastrais(obj)
    raise Falha("A Superlógica não retornou o cadastro do condomínio selecionado.")


def listar_despesas(client, cid, primeiro, ultimo, cancelar, tamanho=50):
    params = dict(idCondominio=cid, comStatus="todas", filtrarpor="vencimento",
                  dtInicio=primeiro.strftime("%m/%d/%Y"), dtFim=ultimo.strftime("%m/%d/%Y"))
    return paginas(client, "despesas/index", params, cancelar, tamanho)


def testar_acesso(client):
    cancelar = Event()
    primeiro = next(condominios(client, cancelar, tamanho=1), None)
    if not primeiro:
        raise Falha("Nenhum condomínio ativo retornado. Confira o acesso.")
    hoje = date.today()
    # Uma lista vazia de despesas é válida. Não importar os dados do teste.
    next(listar_despesas(client, primeiro[0], hoje, hoje, cancelar, tamanho=1), None)


def coletar(client, inicio, fim, cancelar, progresso):
    primeiro = date.fromisoformat(inicio + "-01")
    ultimo = date.fromisoformat(fim + "-01")
    ultimo = ultimo.replace(day=monthrange(ultimo.year, ultimo.month)[1])
    condos = {}
    despesas = []
    for cid, nome, obj in condominios(client, cancelar):
        aviso_sind = detectar_pedir_sindico(obj)
        condos[cid] = (nome, dados_cadastrais(obj)["cnpj"], identificar(obj, True)[2], aviso_sind)
    if not condos:
        raise Falha("Nenhum condomínio ativo retornado. Confira o acesso.")
    for i, cid in enumerate(condos, 1):
        progresso(f"Consultando despesas · {i} de {len(condos)}")
        for row in listar_despesas(client, cid, primeiro, ultimo, cancelar):
            item = despesa(row, cid)
            if item:
                if not inicio <= item["vencimento"][:7] <= fim:
                    raise Falha("Vencimento fora do período solicitado. Confira o formato das datas.")
                despesas.append(item)
    return condos, despesas
