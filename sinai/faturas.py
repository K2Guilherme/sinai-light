"""Identifica e arquiva o PDF original da Light."""
from datetime import datetime
from hashlib import sha256
from pathlib import Path, PureWindowsPath
import os
import re
from tempfile import NamedTemporaryFile

from .superlogica import Falha

MAX_PDF = 15 * 1024 * 1024
MESES = "JAN FEV MAR ABR MAI JUN JUL AGO SET OUT NOV DEZ".split()
EMISSOR = "60444437000146"
RESUMO = re.compile(
    r"(?P<mes>[A-Z]{3})\s*/\s*(?P<ano>20\d{2})\s+"
    r"(?P<venc>\d{2}/\d{2}/20\d{2})\s+R\$\s*(?P<total>[\d.]+,\d{2})"
)
CANHOTO = re.compile(r"\s+(?P<uc>\d[\d.-]{4,20})\s+\**\s*(?P<total>[\d.]+,\d{2})\s+")


def ler_pdf(conteudo):
    import pymupdf

    if not 0 < len(conteudo) <= MAX_PDF or not conteudo.startswith(b"%PDF-"):
        raise Falha("Escolha um PDF de até 15 MB.")
    try:
        with pymupdf.open(stream=conteudo, filetype="pdf") as doc:
            if doc.is_encrypted:
                raise Falha("O PDF está protegido por senha e não pode ser validado.")
            pagina = doc[0]
            texto = pagina.get_text()
            if not texto.strip():
                raise Falha("O PDF não contém texto selecionável (documento digitalizado).")
            resumo = list(RESUMO.finditer(texto))
            if len(resumo) != 1:
                raise ValueError()
            resumo = resumo[0]
            cabecalho = texto[:resumo.start()]
            chaves = set(re.findall(r"\b\d{44}\b", cabecalho))
            if len(chaves) != 1:
                raise ValueError()
            chave = chaves.pop()
            if chave[6:20] != EMISSOR or chave[20:22] != "66":
                raise Falha("O emissor da nota fiscal não corresponde à Light.")
            ref_texto = f"{resumo['mes']}/{resumo['ano']}"
            canhotos = list(re.finditer(
                re.escape(resumo["venc"]) + CANHOTO.pattern + re.escape(ref_texto),
                texto[resumo.end():],
            ))
            if len(canhotos) != 1 or canhotos[0]["total"] != resumo["total"]:
                raise ValueError()
            uc = re.sub(r"\D", "", canhotos[0]["uc"])
            if not 5 <= len(uc) <= 15 or not any(
                re.sub(r"[.\-\s]", "", b[4]) == uc
                for b in pagina.get_text("blocks") if b[1] < pagina.rect.height * .25
            ):
                raise ValueError()
            competencia = f"{resumo['ano']}-{MESES.index(resumo['mes']) + 1:02d}"
            vencimento = datetime.strptime(resumo["venc"], "%d/%m/%Y").date()
    except (RuntimeError, ValueError, IndexError):
        raise Falha("O PDF não confirmou emissor, UC, referência e vencimento no formato da Light.") from None
    return uc, competencia, vencimento


_CACHE_PDF_PASTA = {}


def caminho_pasta_condominio(instalacao):
    nome = " ".join(re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", instalacao["nome"]).split())[:65].strip(" .")
    if not nome or PureWindowsPath(nome).is_reserved():
        nome = f"Condomínio {instalacao['id']}"
    raiz = Path(instalacao["pasta"]).resolve()
    pasta = (raiz / nome).resolve()
    if pasta.parent != raiz:
        raise Falha("A pasta do condomínio precisa ficar dentro da pasta de faturas.")
    return nome, pasta


def pasta_condominio(instalacao):
    nome, pasta = caminho_pasta_condominio(instalacao)
    pasta.mkdir(parents=True, exist_ok=True)
    return nome, pasta


def pdf_local_na_pasta(instalacao, referencia, aceitar_vencimento=False):
    """Confere a pasta física do condomínio por um PDF Light válido da UC e referência alvo.
    Quando aceitar_vencimento=True, também considera um PDF da mesma UC cujo mês de vencimento
    coincide com a referência (ex.: REF 12/2026 com VENC 11/01/2027 ao consultar 01/2027).
    """
    if not instalacao or not instalacao.get("pasta") or not instalacao.get("codigo") or not referencia:
        return None
    try:
        _, pasta = caminho_pasta_condominio(instalacao)
    except (Falha, OSError):
        return None
    if not pasta.is_dir():
        return None
    codigo_alvo = str(instalacao["codigo"])
    try:
        candidatos = sorted(
            (p for p in pasta.iterdir() if p.is_file() and not p.is_symlink() and p.suffix.lower() == ".pdf"),
            key=lambda p: p.name.lower(),
        )
    except OSError:
        return None
    for arq in candidatos:
        try:
            st = arq.stat()
        except OSError:
            continue
        if not 0 < st.st_size <= MAX_PDF:
            continue
        chave_cache = (str(arq), st.st_mtime_ns, st.st_size)
        if chave_cache in _CACHE_PDF_PASTA:
            lido = _CACHE_PDF_PASTA[chave_cache]
        else:
            try:
                conteudo = arq.read_bytes()
                uc, comp, venc = ler_pdf(conteudo)
                lido = (uc, comp, venc, sha256(conteudo).hexdigest())
            except (Falha, OSError):
                lido = None
            if len(_CACHE_PDF_PASTA) > 4096:
                _CACHE_PDF_PASTA.clear()
            _CACHE_PDF_PASTA[chave_cache] = lido
        if lido and lido[0] == codigo_alvo:
            if lido[1] == referencia or (aceitar_vencimento and lido[2].isoformat()[:7] == referencia):
                return arq, lido[1], lido[2], lido[3]
    return None


def gravar_original(pasta, base, extensao, conteudo):
    # Publicar o arquivo completo sem substituir outro PDF.
    with NamedTemporaryFile(dir=pasta, suffix=".tmp", delete=False) as arquivo:
        temporario = Path(arquivo.name)
        arquivo.write(conteudo)
    try:
        indice = 1
        while True:
            sufixo = "" if indice == 1 else f" ({indice})"
            destino = pasta / f"{base}{sufixo}.{extensao}"
            try:
                os.link(temporario, destino)
                break
            except FileExistsError:
                if not destino.is_symlink() and destino.is_file() and destino.stat().st_size == len(conteudo):
                    if destino.read_bytes() == conteudo:
                        break
                indice += 1
    finally:
        temporario.unlink(missing_ok=True)
    return destino


def _reaproveitar_pdf_equivalente(pasta, base, uc, competencia, vencimento):
    """Se já existe na pasta um PDF Light válido da mesma UC/referência/vencimento, reaproveita sem criar (2).pdf."""
    candidato = pasta / f"{base}.pdf"
    if not candidato.is_file() or candidato.is_symlink():
        return None
    try:
        dados = candidato.read_bytes()
        u, c, v = ler_pdf(dados)
        if u == uc and c == competencia and v == vencimento:
            return candidato, sha256(dados).hexdigest()
    except (Falha, OSError):
        return None
    return None


def arquivar(banco, instalacao, referencia, conteudo):
    uc, competencia, vencimento = ler_pdf(conteudo)
    if uc != instalacao["codigo"]:
        raise Falha("A UC do PDF difere da UC selecionada. Confira o cliente e a instalação na Light.")
    if competencia != referencia:
        raise Falha(f"O PDF é de {competencia[5:7]}/{competencia[:4]}. Confira a referência selecionada.")

    nome, pasta = pasta_condominio(instalacao)
    base = f"{nome} - REF {competencia[5:7]}-{competencia[:4]} - VENC {vencimento:%d-%m-%Y} - {uc}"
    reaproveitado = _reaproveitar_pdf_equivalente(pasta, base, uc, competencia, vencimento)
    if reaproveitado is not None:
        destino, chave = reaproveitado
    else:
        chave = sha256(conteudo).hexdigest()
        destino = gravar_original(pasta, base, "pdf", conteudo)
    banco.registrar_fatura(instalacao["id"], competencia, vencimento.isoformat(), destino, chave)
    return destino.name


def arquivar_outra_uc(banco, instalacao_origem, conteudo):
    """Arquiva na pasta do condomínio um PDF Light válido pertencente a outra UC do mesmo condomínio."""
    uc, competencia, vencimento = ler_pdf(conteudo)
    nome, pasta = pasta_condominio(instalacao_origem)
    base = f"{nome} - REF {competencia[5:7]}-{competencia[:4]} - VENC {vencimento:%d-%m-%Y} - UC {uc}"
    reaproveitado = _reaproveitar_pdf_equivalente(pasta, base, uc, competencia, vencimento)
    if reaproveitado is not None:
        destino, chave = reaproveitado
    else:
        chave = sha256(conteudo).hexdigest()
        destino = gravar_original(pasta, base, "pdf", conteudo)
    # Se essa UC irmã já estiver cadastrada neste condomínio, registra também no histórico/painel.
    with banco.conexao() as db:
        irma = db.execute(
            "SELECT id FROM instalacoes WHERE id_condominio=? AND codigo=?",
            (instalacao_origem["id_condominio"], uc),
        ).fetchone()
    if irma:
        banco.registrar_fatura(irma["id"], competencia, vencimento.isoformat(), destino, chave)
    return destino.name, uc, competencia


def arquivar_em_dia(banco, instalacao, referencia, uc_portal):
    nome, pasta = pasta_condominio(instalacao)
    agora = datetime.now().astimezone()
    ref_br = f"{referencia[5:7]}/{referencia[:4]}"
    codigo = instalacao["codigo"]
    texto = "\n".join([
        "Sinai Connect - Consulta de faturas da Light",
        f"Condomínio: {instalacao['nome']}",
        f"UC do cadastro: {codigo}",
        f"UC exibida na Light: {uc_portal}",
        f"Referência solicitada: {ref_br}",
        "Situação: em dia na data da consulta.",
        "Evidência no portal: Em Aberto (0) e mensagem de contas em dia, sem filtro de período.",
        f"Consultado em: {agora:%d/%m/%Y %H:%M:%S %z}",
        "",
    ])
    base = f"{nome} - REF {ref_br.replace('/', '-')} - UC {codigo} - EM DIA"
    conteudo = texto.encode("utf-8")
    destino = gravar_original(pasta, base, "txt", conteudo)
    banco.registrar_consulta(instalacao["id"], referencia, "em_dia", "Em dia confirmado pela Light.",
                            destino, sha256(conteudo).hexdigest())
    return destino.name


def resetar_pasta_para_mes(raiz: Path, mes_alvo: str) -> dict:
    """Move PDFs/TXTs de outros meses para Historico/AAAA-MM/ sem apagar nada."""
    import shutil

    raiz = Path(raiz).resolve()
    if not raiz.exists():
        return {"mes": mes_alvo, "arquivados": 0, "mantidos": 0}
    arquivados = 0
    mantidos = 0
    padrao_ref = re.compile(r"\bREF\s+(\d{2})-(\d{4})\b", re.I)
    for pasta in sorted(raiz.iterdir(), key=lambda p: p.name.lower()):
        if not pasta.is_dir() or pasta.is_symlink() or pasta.name.lower() == "historico":
            continue
        for arq in sorted(pasta.iterdir(), key=lambda p: p.name.lower()):
            if not arq.is_file() or arq.is_symlink() or arq.suffix.lower() not in (".pdf", ".txt"):
                continue
            m = padrao_ref.search(arq.name)
            comp = f"{m[2]}-{m[1]}" if m else None
            if comp == mes_alvo:
                mantidos += 1
                continue
            subpasta = pasta / "Historico" / (comp or "anteriores")
            subpasta.mkdir(parents=True, exist_ok=True)
            destino = subpasta / arq.name
            indice = 2
            while destino.exists():
                destino = subpasta / f"{arq.stem} ({indice}){arq.suffix}"
                indice += 1
            shutil.move(str(arq), str(destino))
            arquivados += 1
    return {"mes": mes_alvo, "arquivados": arquivados, "mantidos": mantidos}
