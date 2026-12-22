"""Interpretação auxiliar opcional via Google Gemini (texto + visão, fora do login e sem decidir quitação)."""
import base64
import json
import re

import httpx

MODELO_GEMINI = "gemini-2.5-flash"
URL_BASE_GEMINI = "https://generativelanguage.googleapis.com/v1beta/models"
URL_GEMINI = f"{URL_BASE_GEMINI}/{MODELO_GEMINI}:generateContent"

_ACOES_PERMITIDAS = frozenset({"clicar_texto", "pressionar_escape", "nenhuma"})
_ESTADOS_TELA = frozenset({"carregando", "bloqueado", "com_faturas", "faturas_em_dia", "login", "erro"})
_TEXTOS_PROIBIDOS = re.compile(
    r"(?:ativar\s+fatura|fatura\s+por\s+e-?mail|pagar|pix|cart[aã]o|copiar|sair|desconectar|"
    r"desvincular|criar\s+novo\s+v[ií]nculo|excluir|remover|cancelar\s+conta|"
    r"encerramento|parcelamento|religa[çc][aã]o|trocar\s+senha)",
    re.IGNORECASE,
)


def sanitizar_texto(texto, limite=1400):
    limpo = str(texto or "")
    limpo = re.sub(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b", "[CNPJ]", limpo)
    limpo = re.sub(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b", "[CPF]", limpo)
    limpo = re.sub(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b", "[EMAIL]", limpo)
    limpo = re.sub(r"\b\d{16,}\b", "[NUMERO]", limpo)
    limpo = re.sub(r"\s+", " ", limpo).strip()
    return limpo[:limite]


def validar_chave_gemini(chave_api, transporte=None):
    """Valida a chave da API do Google Gemini sem colocá-la na URL."""
    chave = (chave_api or "").strip()
    if not chave:
        return False
    try:
        with httpx.Client(timeout=10, transport=transporte, trust_env=False) as client:
            resp = client.get(
                f"{URL_BASE_GEMINI}/{MODELO_GEMINI}",
                headers={"x-goog-api-key": chave},
            )
        return resp.status_code == 200
    except httpx.HTTPError:
        return False


def _extrair_json(dados):
    try:
        texto = dados["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError):
        return None
    if not isinstance(texto, str):
        return None
    limpo = texto.strip()
    if limpo.startswith("```"):
        limpo = re.sub(r"^```(?:json)?\s*|\s*```$", "", limpo, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        obj = json.loads(limpo)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _chamar_gemini(chave_api, prompt, screenshot_png=None, transporte=None, max_tokens=220):
    if not chave_api:
        return None
    partes = [{"text": prompt}]
    if screenshot_png:
        partes.append({
            "inline_data": {
                "mime_type": "image/png",
                "data": base64.b64encode(screenshot_png).decode("ascii"),
            }
        })
    corpo = {
        "contents": [{"parts": partes}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
            "maxOutputTokens": max_tokens,
        },
    }
    try:
        with httpx.Client(timeout=14, transport=transporte, trust_env=False) as client:
            resp = client.post(
                URL_GEMINI,
                headers={"x-goog-api-key": chave_api, "Content-Type": "application/json"},
                json=corpo,
            )
        if resp.status_code != 200:
            return None
        return _extrair_json(resp.json())
    except Exception:
        return None


def _sanitizar_acao(dados):
    acao = str(dados.get("acao") or "").strip()
    if acao not in _ACOES_PERMITIDAS:
        return "nenhuma", ""
    texto = " ".join(str(dados.get("texto") or "").split())
    if acao == "clicar_texto":
        if not texto or len(texto) > 80 or _TEXTOS_PROIBIDOS.search(texto):
            return "nenhuma", ""
        return acao, texto
    return acao, ""


def _formatar_botoes(botoes_visiveis):
    limpos = [
        " ".join(str(b).split())[:60]
        for b in (botoes_visiveis or [])[:35]
        if str(b).strip()
    ]
    return "\n".join(f"- {b}" for b in limpos) or "(nenhum botão listado)"


def desambiguar_cliente(chave_api, nome_condominio, opcoes, transporte=None):
    """Retorna o índice (0-based) se houver correspondência inequívoca entre o condomínio e as opções."""
    if not chave_api or not nome_condominio or not opcoes:
        return None
    lista = "\n".join(f"{i}: {sanitizar_texto(op, 180)}" for i, op in enumerate(opcoes[:20]))
    prompt = (
        "Você compara o nome de um condomínio com uma lista de nomes abreviados do portal da Light.\n"
        f"Condomínio procurado: {sanitizar_texto(nome_condominio, 180)}\n"
        f"Opções na tela:\n{lista}\n\n"
        "Responda APENAS JSON no formato {\"indice\": numero_inteiro_ou_null}. "
        "Retorne um índice SOMENTE se houver correspondência inequívoca e única (mesmo abreviada, como CD/COND/ED/EDIF). "
        "Se houver dúvida, ambiguidade ou nenhuma correspondência clara, retorne {\"indice\": null}."
    )
    res = _chamar_gemini(chave_api, prompt, transporte=transporte, max_tokens=80)
    if not isinstance(res, dict):
        return None
    idx = res.get("indice")
    if isinstance(idx, int) and 0 <= idx < len(opcoes):
        return idx
    return None


def interpretar_tela_portal(chave_api, texto_tela, contexto="segunda_via", transporte=None):
    """Classifica um aviso/tela inesperada fora do login a partir do texto sanitizado."""
    if not chave_api or not texto_tela:
        return None
    prompt = (
        f"Você analisa o texto visível da tela '{contexto}' da Agência Virtual da Light (RJ).\n"
        "Classifique em uma categoria: "
        "'erro_dados' (CPF/CNPJ/CEP inválidos ou não encontrados), "
        "'modal_fechavel' (pesquisa de satisfação, campanha ou aviso fechável), "
        "'indisponivel' (erro/manutenção do site da Light), ou "
        "'intervencao_humana' (outro caso que exige o operador).\n"
        "Responda APENAS JSON: {\"categoria\": \"...\", \"resumo\": \"frase curta de até 110 caracteres em português\"}.\n\n"
        f"Texto da tela:\n{sanitizar_texto(texto_tela)}"
    )
    res = _chamar_gemini(chave_api, prompt, transporte=transporte, max_tokens=160)
    if not isinstance(res, dict):
        return None
    cat = res.get("categoria")
    resumo = str(res.get("resumo") or "").strip()[:140]
    if cat in ("erro_dados", "modal_fechavel", "indisponivel", "intervencao_humana") and resumo:
        return {"categoria": cat, "resumo": resumo}
    return None


def analisar_bloqueio_tela(chave_api, screenshot_png, botoes_visiveis, contexto="portal", transporte=None):
    """Usa Gemini Vision para destravar popups/banners desconhecidos fora do login."""
    if not chave_api or not screenshot_png:
        return None
    prompt = (
        "Você é um assistente de recuperação de tela da Agência Virtual da Light (RJ).\n"
        "Analise a captura de tela e indique APENAS como fechar um popup, pesquisa de satisfação, "
        "campanha ou aviso que esteja bloqueando a tela, SEM sair da conta, SEM desvincular cliente, "
        "SEM pagar nada e SEM ativar serviços.\n"
        f"Contexto atual: {contexto}\n"
        f"Botões visíveis:\n{_formatar_botoes(botoes_visiveis)}\n\n"
        "Responda SOMENTE JSON: "
        '{"acao": "clicar_texto" | "pressionar_escape" | "nenhuma", '
        '"texto": "texto exato do botão apenas se acao=clicar_texto", "motivo": "explicação curta"}'
    )
    res = _chamar_gemini(chave_api, prompt, screenshot_png=screenshot_png, transporte=transporte, max_tokens=180)
    if not isinstance(res, dict):
        return None
    acao, texto = _sanitizar_acao(res)
    if acao == "nenhuma":
        return None
    motivo = " ".join(str(res.get("motivo") or "").split())[:160]
    return {"acao": acao, "texto": texto, "motivo": motivo}


def inspecionar_tela_visual(chave_api, screenshot_png, botoes_visiveis, contexto="central", transporte=None):
    """Usa Gemini Vision para diagnosticar uma tela travada antes de esperar timeout."""
    if not chave_api or not screenshot_png:
        return None
    prompt = (
        "Você é um assistente de conferência visual da Agência Virtual da Light (RJ).\n"
        f"Analise a captura de tela atual (contexto: {contexto}) e informe o estado real da página.\n"
        "Estados possíveis:\n"
        '- "carregando": tela ainda carregando, spinner ou área principal em branco;\n'
        '- "bloqueado": popup, campanha ou pesquisa na frente impedindo interação (indique acao e texto seguro para fechar);\n'
        '- "com_faturas": aparecem cartões de fatura ou botão Baixar visível;\n'
        '- "faturas_em_dia": aparece claramente mensagem de contas em dia / sem débitos;\n'
        '- "login": voltou para a tela de login;\n'
        '- "erro": mensagem de erro explícita, acesso negado ou cliente sem instalações.\n'
        f"Botões visíveis:\n{_formatar_botoes(botoes_visiveis)}\n\n"
        "Responda SOMENTE JSON: "
        '{"estado": "carregando"|"bloqueado"|"com_faturas"|"faturas_em_dia"|"login"|"erro", '
        '"acao": "clicar_texto"|"pressionar_escape"|"nenhuma", '
        '"texto": "texto exato do botão apenas se acao=clicar_texto", "motivo": "frase curta em português"}'
    )
    res = _chamar_gemini(chave_api, prompt, screenshot_png=screenshot_png, transporte=transporte, max_tokens=200)
    if not isinstance(res, dict):
        return None
    estado = str(res.get("estado") or "").strip()
    if estado not in _ESTADOS_TELA:
        return None
    acao, texto = _sanitizar_acao(res)
    motivo = " ".join(str(res.get("motivo") or "").split())[:160]
    return {"estado": estado, "acao": acao, "texto": texto, "motivo": motivo}
