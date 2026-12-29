"""Integração da Light com a API Infosimples (contas/light/download-cep)."""
from __future__ import annotations

import base64
import os
from pathlib import Path
import re
import sqlite3
from typing import Any
import unicodedata

import httpx

from . import cofre
from .faturas import MAX_PDF, ler_pdf
from .portal import EmDia, janela_referencias
from .superlogica import Falha

URL_LIGHT_DOWNLOAD_CEP = "https://api.infosimples.com/api/v2/consultas/contas/light/download-cep"
TIMEOUT_INFOSIMPLES = 600.0
RAIZ_LIGHT = Path(__file__).resolve().parent.parent


def _norm(texto: str) -> str:
    sem_acento = "".join(
        ch for ch in unicodedata.normalize("NFKD", str(texto or ""))
        if not unicodedata.combining(ch)
    )
    return sem_acento.lower()


def _ler_token_hub_ou_funesbom() -> str:
    """Reutiliza automaticamente o token Infosimples salvo no Sinai Hub ou no FUNESBOM."""
    base = RAIZ_LIGHT.parent
    # 1) Cofre DPAPI do Sinai Hub (dados/iptu_token.bin)
    for nome_hub in ("Sinai Hub", "sinai-hub"):
        arq_hub = base / nome_hub / "dados" / "iptu_token.bin"
        if arq_hub.is_file():
            try:
                tok = cofre.revelar(arq_hub.read_bytes()).strip()
                if tok:
                    return tok
            except Exception:
                continue
    # 2) Banco SQLite do FUNESBOM (dados/sinai_funesbom.sqlite3)
    for nome_pasta in ("sinai-funesbom", "Projeto FUNESBOM"):
        db_sb = base / nome_pasta / "dados" / "sinai_funesbom.sqlite3"
        if db_sb.is_file():
            try:
                conn = sqlite3.connect(db_sb, timeout=5)
                try:
                    row = conn.execute(
                        "SELECT valor FROM configuracoes WHERE chave='infosimples_token'"
                    ).fetchone()
                finally:
                    conn.close()
                if row and row[0]:
                    tok = cofre.revelar(bytes(row[0])).strip()
                    if tok:
                        return tok
            except Exception:
                continue
    return os.environ.get("INFOSIMPLES_TOKEN", "").strip()


def obter_token_infosimples(banco=None) -> str:
    if banco is not None and hasattr(banco, "ler_infosimples"):
        tok = banco.ler_infosimples()
        if tok:
            return tok
    return _ler_token_hub_ou_funesbom()


def _extrair_candidatos_pdf(resp_json: dict[str, Any]) -> list[str]:
    candidatos: list[str] = []
    data = resp_json.get("data") or []
    itens = data if isinstance(data, list) else ([data] if isinstance(data, dict) else [])

    chaves_pdf = ("pdf_obtido", "url_pdf", "pdf_url", "fatura_pdf_url", "guia_url_pdf", "pdf", "arquivo_pdf")
    for item in itens:
        if not isinstance(item, dict):
            continue
        for chave in chaves_pdf:
            val = item.get(chave)
            if isinstance(val, str) and val.strip():
                candidatos.append(val.strip())
        # Também verifica listas internas (ex.: faturas / contas)
        for subchave in ("faturas", "contas", "boletos"):
            sub = item.get(subchave)
            if isinstance(sub, list):
                for s in sub:
                    if isinstance(s, dict):
                        for chave in chaves_pdf:
                            val = s.get(chave)
                            if isinstance(val, str) and val.strip():
                                candidatos.append(val.strip())

    for rec in (resp_json.get("site_receipts") or []):
        if isinstance(rec, str) and rec.strip():
            if ".pdf" in rec.lower():
                candidatos.insert(0, rec.strip())
            else:
                candidatos.append(rec.strip())

    return list(dict.fromkeys(candidatos))


def _baixar_ou_decodificar_pdf(client: httpx.Client, valor: str) -> bytes | None:
    bruto = str(valor or "").strip()
    if not bruto:
        return None
    if bruto.startswith(("http://", "https://")):
        resp = client.get(bruto, timeout=60.0, follow_redirects=True)
        if resp.status_code == 200 and resp.content.startswith(b"%PDF-") and len(resp.content) <= MAX_PDF:
            return resp.content
        return None
    # Suporte caso a API retorne o PDF em Base64 ou data URI
    if bruto.startswith("data:application/pdf;base64,"):
        bruto = bruto.split(",", 1)[1]
    try:
        dec = base64.b64decode(bruto, validate=True)
        if dec.startswith(b"%PDF-") and len(dec) <= MAX_PDF:
            return dec
    except Exception:
        pass
    return None


def _eh_mensagem_em_dia(resp_json: dict[str, Any]) -> bool:
    partes = [
        str(resp_json.get("code_message") or ""),
        " ".join(str(e) for e in (resp_json.get("errors") or [])),
    ]
    data = resp_json.get("data") or []
    if isinstance(data, list) and data and isinstance(data[0], dict):
        partes.append(str(data[0].get("mensagem") or ""))
        partes.append(str(data[0].get("situacao") or ""))
    texto = _norm(" ".join(partes))
    return any(
        termo in texto
        for termo in (
            "em dia", "sem debito", "nao ha fatura", "nao existem faturas",
            "nenhuma fatura em aberto", "sem fatura em aberto", "quitad",
        )
    )


def consultar_light_via_cep(
    *,
    token: str,
    instalacao: str,
    cpf: str = "",
    cnpj: str = "",
    cep: str = "",
    referencia: str,
    janela_meses: bool = False,
    cancelar=None,
    informar=None,
    salvar_pdf=None,
    ao_descartar_outra_uc=None,
    diagnostico=None,
) -> str:
    """Consulta a 2ª via da Light via Infosimples (contas/light/download-cep) e valida o PDF."""
    tok = str(token or "").strip()
    if not tok:
        raise Falha("Token da API Infosimples não configurado. Configure em Integrações no Sinai Hub.")

    uc = re.sub(r"\D", "", str(instalacao or ""))
    cnpj_d = re.sub(r"\D", "", str(cnpj or ""))
    cpf_d = re.sub(r"\D", "", str(cpf or ""))
    cep_d = re.sub(r"\D", "", str(cep or ""))

    if not uc:
        raise Falha("Instalação (UC) ausente no cadastro.")
    if not cep_d:
        raise Falha("CEP não encontrado no cadastro/Superlógica para consulta via CEP na Infosimples.")
    if not cnpj_d and not cpf_d:
        raise Falha("CPF/CNPJ não encontrado no cadastro/Superlógica para consulta via CEP na Infosimples.")

    args: dict[str, str] = {
        "cep": cep_d,
        "instalacao": uc,
        "token": tok,
        "timeout": "600",
    }
    if cnpj_d:
        args["cnpj"] = cnpj_d
    else:
        args["cpf"] = cpf_d

    if cancelar and cancelar.is_set():
        raise Falha("Captura cancelada.")
    if informar:
        informar("Consultando Light via API Infosimples (Download via CEP)…")
    if diagnostico:
        diagnostico("infosimples_requisicao", uc=uc, cep=cep_d, doc="cnpj" if cnpj_d else "cpf")

    try:
        with httpx.Client(timeout=TIMEOUT_INFOSIMPLES) as client:
            resp = client.post(URL_LIGHT_DOWNLOAD_CEP, data=args)
            resp.raise_for_status()
            resp_json = resp.json()

            if cancelar and cancelar.is_set():
                raise Falha("Captura cancelada.")

            code = resp_json.get("code")
            if code != 200:
                if _eh_mensagem_em_dia(resp_json):
                    raise EmDia(uc)
                if code == 603:
                    raise Falha(
                        "Código 603 — Serviço 'Contas / Light / Download via CEP' ainda é Restrito no seu Token Infosimples. "
                        "Solicite a liberação no painel da Infosimples ou use o modo Edge."
                    )
                erros = "; ".join(str(e) for e in (resp_json.get("errors") or []) if e)
                msg_api = str(resp_json.get("code_message") or "Erro na Infosimples.")
                detalhe = f"Código {code} ({msg_api}){f': {erros}' if erros else ''}"
                raise Falha(detalhe)

            candidatos = _extrair_candidatos_pdf(resp_json)
            if not candidatos:
                if _eh_mensagem_em_dia(resp_json):
                    raise EmDia(uc)
                raise Falha("A API Infosimples respondeu sucesso, mas não retornou o PDF da fatura.")

            if informar:
                informar("Baixando e validando o PDF retornado pela Infosimples…")

            pdf_bytes = None
            for cand in candidatos:
                pdf_bytes = _baixar_ou_decodificar_pdf(client, cand)
                if pdf_bytes:
                    break

            if not pdf_bytes:
                if _eh_mensagem_em_dia(resp_json):
                    raise EmDia(uc)
                raise Falha("Não foi possível baixar um PDF válido da resposta da Infosimples.")

    except (Falha, EmDia):
        raise
    except httpx.HTTPError as exc:
        raise Falha(f"Falha de comunicação com a API Infosimples: {type(exc).__name__}") from None

    uc_pdf, comp_pdf, venc_pdf = ler_pdf(pdf_bytes)
    if uc_pdf != uc:
        if ao_descartar_outra_uc:
            try:
                ao_descartar_outra_uc(pdf_bytes)
            except Exception:
                pass
        raise Falha(f"O PDF retornado pela Infosimples pertence à UC {uc_pdf}, diferente da UC {uc}.")

    alvos_ref = janela_referencias(referencia, janela_meses)
    venc_mes_pdf = venc_pdf.isoformat()[:7]
    if comp_pdf in alvos_ref or venc_mes_pdf in alvos_ref:
        ref_alvo = comp_pdf
    else:
        raise Falha(
            f"A fatura mais recente retornada é de {comp_pdf[5:7]}/{comp_pdf[:4]} "
            f"(venc. {venc_pdf:%d/%m/%Y}), fora da janela de {referencia[5:7]}/{referencia[:4]}."
        )

    if diagnostico:
        diagnostico("infosimples_pdf_validado", uc=uc_pdf, comp=comp_pdf, venc=venc_pdf.isoformat())

    return salvar_pdf(pdf_bytes, ref_alvo=ref_alvo)
