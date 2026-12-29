from datetime import date, datetime
import json
from pathlib import Path
import sqlite3
from threading import Event, Lock, Thread
from typing import Literal

if __name__ == "__main__":
    # O botão Executar do editor também deve iniciar o painel a partir deste arquivo.
    import runpy
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    runpy.run_module("iniciar", run_name="__main__")
    raise SystemExit(0)

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr

from .banco import Banco
from .faturas import MAX_PDF, arquivar, arquivar_em_dia, arquivar_outra_uc, pdf_local_na_pasta, resetar_pasta_para_mes
from .infosimples import consultar_light_via_cep, obter_token_infosimples
from .portal import EmDia, abrir_edge, receber_pdf
from .superlogica import cadastro_condominio, cliente, coletar, dados_cadastrais, Falha, testar_acesso

RAIZ = Path(__file__).resolve().parent.parent
WEB = RAIZ / "web"
PORTA = 8766
ORIGEM = f"http://127.0.0.1:{PORTA}"
INTERVALO_LOTE = 2.5


class Cadastro(BaseModel):
    nome: str = Field(default="", max_length=180)
    id_condominio: str = Field(default="", max_length=64)
    codigo: str = Field(min_length=1, max_length=40)
    cnpj: str = Field(default="", pattern=r"^(?:\d{14}|\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})?$")


class Superlogica(BaseModel):
    app_token: SecretStr
    access_token: SecretStr


class Gemini(BaseModel):
    chave: SecretStr


class Periodo(BaseModel):
    inicio: str
    fim: str


class Captura(BaseModel):
    id_instalacao: int
    referencia: str
    entrada: Literal["automatico", "login", "segunda_via", "infosimples_cep"] = "automatico"
    headless: bool = False
    janela_meses: bool = False


class LoteCaptura(BaseModel):
    instalacoes: list[int] = Field(min_length=1, max_length=500)
    referencia: str
    entrada: Literal["automatico", "login", "segunda_via", "infosimples_cep"] = "automatico"
    headless: bool = False
    janela_meses: bool = False


class AcessoLight(BaseModel):
    usuario: SecretStr
    senha: SecretStr


class ResetCiclo(BaseModel):
    mes: str


def validar_mes(valor):
    try:
        dt = date.fromisoformat(valor + "-01")
        if dt.isoformat()[:7] != valor or not 1900 <= dt.year <= 2100:
            raise ValueError()
    except ValueError:
        raise Falha("Informe um mês válido no formato AAAA-MM.") from None


def segredo(valor):
    token = valor.get_secret_value().strip()
    if not 1 <= len(token) <= 4096 or not token.isascii() or not token.isprintable() or " " in token:
        raise Falha("Confira as chaves informadas.")
    return token


def criar(caminho=RAIZ / "dados" / "sinai_light.sqlite3", transporte=None):
    banco = Banco(caminho)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.banco = banco
    trava = Lock()
    validando = Event()
    cancelar = Event()
    estado = {"ativo": False, "mensagem": "", "erro": False}
    trava_captura = Lock()
    cancelar_captura = Event()
    trocar_acesso = Event()
    captura = {"ativo": False, "mensagem": "", "erro": False, "entrada": None, "outra_entrada": False}
    lote = {}

    @app.middleware("http")
    async def local(request: Request, call_next):
        h = request.headers
        if h.get("host") != ORIGEM.split("//")[1] or h.get("origin", ORIGEM) != ORIGEM:
            return JSONResponse({"erro": "Origem inválida."}, 403)
        if request.method != "GET" and h.get("x-sinai") != "local":
            return JSONResponse({"erro": "Abra o painel local."}, 403)
        resp = await call_next(request)
        resp.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'"
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    @app.exception_handler(RequestValidationError)
    async def invalido(request, erro):
        campos = [
            ".".join(str(p) for p in e.get("loc", ()) if p != "body")
            for e in (erro.errors() or [])
        ]
        detalhe = f" ({', '.join(dict.fromkeys(c for c in campos if c))})" if campos else ""
        return JSONResponse({"erro": f"Confira os campos informados{detalhe}."}, 422)

    @app.exception_handler(Falha)
    async def falha(request, erro):
        return JSONResponse({"erro": str(erro)}, 400)

    @app.exception_handler(OSError)
    async def falha_local(request, erro):
        return JSONResponse({"erro": "Falha local. Confira o usuário do Windows e o acesso ao banco."}, 500)

    @app.get("/")
    def inicio():
        return FileResponse(WEB / "index.html")

    @app.get("/api/painel")
    def painel(mes: str):
        validar_mes(mes)
        return banco.painel(mes)

    @app.post("/api/instalacoes")
    def cadastro(dados: Cadastro):
        return {"id": banco.manual(dados.nome, dados.id_condominio, dados.codigo, dados.cnpj)}

    @app.post("/api/superlogica")
    def conectar(dados: Superlogica):
        tokens = dict(app_token=segredo(dados.app_token), access_token=segredo(dados.access_token))
        with trava:
            if estado["ativo"]:
                raise Falha("Aguarde ou cancele a sincronização.")
            if validando.is_set():
                raise Falha("Aguarde a validação das chaves.")
            validando.set()
        try:
            with cliente(tokens, transporte) as client:
                testar_acesso(client)
            banco.segredos(**tokens)
            with trava:
                estado.update(mensagem="", erro=False)
        finally:
            validando.clear()
        return {"ok": True}

    @app.post("/api/gemini")
    def gemini(dados: Gemini):
        banco.segredos(gemini=segredo(dados.chave))
        return {"ok": True}

    @app.delete("/api/{servico}")
    def remover(servico: str):
        with trava:
            if servico == "superlogica":
                if validando.is_set():
                    raise Falha("Aguarde a validação das chaves.")
                if estado["ativo"]:
                    raise Falha("Aguarde ou cancele a sincronização.")
                banco.segredos(app_token=None, access_token=None)
            elif servico == "gemini":
                banco.segredos(gemini=None)
            else:
                raise Falha("Serviço inválido.")
        return {"ok": True}

    def progresso(msg):
        with trava:
            estado["mensagem"] = msg

    def executar(p, tokens):
        erro = True
        try:
            with cliente(tokens, transporte) as client:
                condos, despesas = coletar(client, p.inicio, p.fim, cancelar, progresso)
            with trava:
                if cancelar.is_set():
                    raise Falha("Sincronização cancelada. Dados anteriores preservados.")
                banco.importar(condos, despesas, p.inicio, p.fim)
            n, m = len(condos), len(despesas)
            msg = (f"{n} condomínio{'s' if n != 1 else ''} e "
                   f"{m} despesa{'s' if m != 1 else ''} de energia no período.")
            erro = False
        except Falha as exc:
            msg = str(exc)
        except Exception:
            msg = "Falha ao sincronizar. Confira o acesso ao banco e o formato dos dados."
        with trava:
            estado.update(ativo=False, mensagem=msg, erro=erro)

    @app.post("/api/sincronizar", status_code=202)
    def iniciar(p: Periodo):
        validar_mes(p.inicio)
        validar_mes(p.fim)
        if p.inicio > p.fim:
            raise Falha("O mês inicial deve preceder ou coincidir com o final.")
        with trava:
            if validando.is_set():
                raise Falha("Aguarde a validação das chaves.")
            if estado["ativo"]:
                raise Falha("Sincronização já em andamento.")
            tokens = banco.tokens()
            if len(tokens) != 2:
                raise Falha("Salve os dois tokens do Superlógica primeiro.")
            cancelar.clear()
            estado.update(ativo=True, mensagem="Consultando condomínios…", erro=False)
            Thread(target=executar, args=(p, tokens), daemon=True).start()
        return {"ok": True}

    @app.get("/api/sincronizar")
    def andamento():
        with trava:
            return estado.copy()

    @app.post("/api/cancelar")
    def parar():
        with trava:
            cancelar.set()
        return {"ok": True}

    @app.get("/api/captura")
    def andamento_captura():
        with trava_captura:
            return captura.copy()

    def dados_acesso(instalacao, cache=None):
        cid = instalacao["id_condominio"]
        if cache is not None and cid in cache:
            return cache[cid]
        dados = dados_cadastrais(instalacao)
        if not cid.isdecimal():
            resultado = (dados, "Cadastro local")
        else:
            tokens = banco.tokens()
            if len(tokens) != 2:
                resultado = (dados, "Superlógica desconectada")
            else:
                try:
                    with cliente(tokens, transporte) as client:
                        resultado = (cadastro_condominio(client, cid), "Superlógica")
                except Falha as exc:
                    resultado = (dados, str(exc))
        if cache is not None:
            cache[cid] = resultado
        return resultado

    def registrar_diagnostico(iid, referencia):
        log_path = Path(caminho).parent / "captura-light.log"
        def gravar(etapa, **extra):
            registro = {
                "hora": datetime.now().isoformat(timespec="seconds"),
                "instalacao": iid,
                "referencia": referencia,
                "etapa": etapa,
                **{k: str(v)[:160] for k, v in extra.items() if v is not None},
            }
            try:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("a", encoding="utf-8") as arq:
                    arq.write(json.dumps(registro, ensure_ascii=False) + "\n")
            except OSError:
                pass
        return gravar

    @app.get("/api/captura/dados/{iid}")
    def consultar_dados_captura(iid: int):
        dados, origem = dados_acesso(banco.instalacao_para_captura(iid))
        campos = [campo.upper() for campo in ("cnpj", "cpf", "cep")
                  if dados[campo] and (campo != "cpf" or not dados["cnpj"])]
        return {"campos": campos, "origem": origem}

    @app.get("/api/light/acesso-padrao")
    def estado_acesso_light_padrao():
        return {"salvo": banco.tem_acesso_light_padrao()}

    @app.post("/api/light/acesso-padrao")
    def guardar_acesso_light_padrao(acesso: AcessoLight):
        usuario = acesso.usuario.get_secret_value().strip()
        senha = acesso.senha.get_secret_value()
        if not 1 <= len(usuario) <= 254 or not 1 <= len(senha) <= 512:
            raise Falha("Confira o usuário e a senha da Light.")
        if not usuario.isprintable() or not senha.isprintable():
            raise Falha("Confira os caracteres no usuário e na senha da Light.")
        banco.salvar_acesso_light_padrao(usuario, senha)
        return {"salvo": True}

    @app.delete("/api/light/acesso-padrao")
    def apagar_acesso_light_padrao():
        banco.remover_acesso_light_padrao()
        return {"salvo": False}

    @app.get("/api/light/acesso/{iid}")
    def estado_acesso_light(iid: int):
        cid = banco.instalacao_para_captura(iid)["id_condominio"]
        return {"salvo": banco.tem_acesso_light(cid)}

    @app.post("/api/light/acesso/{iid}")
    def guardar_acesso_light(iid: int, acesso: AcessoLight):
        usuario = acesso.usuario.get_secret_value().strip()
        senha = acesso.senha.get_secret_value()
        if not 1 <= len(usuario) <= 254 or not 1 <= len(senha) <= 512:
            raise Falha("Confira o usuário e a senha da Light.")
        if not usuario.isprintable() or not senha.isprintable():
            raise Falha("Confira os caracteres no usuário e na senha da Light.")
        cid = banco.instalacao_para_captura(iid)["id_condominio"]
        banco.salvar_acesso_light(cid, usuario, senha)
        return {"salvo": True}

    @app.delete("/api/light/acesso/{iid}")
    def apagar_acesso_light(iid: int):
        cid = banco.instalacao_para_captura(iid)["id_condominio"]
        banco.remover_acesso_light(cid)
        return {"salvo": False}

    def capturar(p, instalacao, perfil, cancelar, trocar, informar, rota, mostrar=None, sessao=None, cache_dados=None):
        iid = instalacao["id"]
        diag = registrar_diagnostico(iid, p.referencia)
        try:
            if cancelar.is_set():
                raise Falha("Captura cancelada.")
            existente = pdf_local_na_pasta(instalacao, p.referencia, aceitar_vencimento=p.janela_meses)
            if existente is not None:
                arq_local, comp_local, venc_local, sha_local = existente
                banco.registrar_fatura(iid, comp_local, venc_local.isoformat(), arq_local, sha_local)
                estado = "salva"
                msg = f"PDF já salvo na pasta local: {arq_local.name} (consulta pulada)."
                diag("ja_salvo_na_pasta", arquivo=arq_local.name)
                diag("concluida", estado=estado)
                return estado, msg
            informar("Consultando o cadastro do condomínio na Superlógica…")
            dados, _ = dados_acesso(instalacao, cache_dados)
            dados = dict(dados)
            if instalacao.get("cnpj_compartilhado"):
                dados["cnpj"] = ""
                diag("cnpj_compartilhado_ignorado")
            # Prioriza CNPJ, CPF e CEP extraídos da própria descrição da despesa Light no Superlógica.
            if instalacao.get("cnpj_despesa"):
                dados["cnpj"] = instalacao["cnpj_despesa"]
            if instalacao.get("cpf_despesa"):
                dados["cpf"] = instalacao["cpf_despesa"]
            if instalacao.get("cep_despesa"):
                dados["cep"] = instalacao["cep_despesa"]
            if cancelar.is_set():
                raise Falha("Captura cancelada.")
            vencidas_encontradas = []
            outras_abertas_encontradas = []

            def salvar_pdf_capturado(pdf, ref_alvo=None, vencidas=()):
                vencidas_encontradas.extend(vencidas or ())
                try:
                    return arquivar(banco, instalacao, ref_alvo or p.referencia, pdf)
                except Falha as exc:
                    if "UC do PDF difere" in str(exc):
                        try:
                            nome_outro, uc_outro, _comp_outro = arquivar_outra_uc(banco, instalacao, pdf)
                            raise Falha(
                                f"A UC do PDF ({uc_outro}) difere da UC selecionada. "
                                f"PDF salvo mesmo assim na pasta em {nome_outro}."
                            ) from None
                        except Falha:
                            raise
                        except OSError:
                            pass
                    raise

            if p.entrada == "infosimples_cep":
                rota("infosimples_cep", False)
                nome = consultar_light_via_cep(
                    token=obter_token_infosimples(banco),
                    instalacao=instalacao["codigo"],
                    cpf=dados.get("cpf", ""),
                    cnpj=dados.get("cnpj", ""),
                    cep=dados.get("cep", ""),
                    referencia=p.referencia,
                    janela_meses=p.janela_meses,
                    cancelar=cancelar,
                    informar=informar,
                    salvar_pdf=salvar_pdf_capturado,
                    ao_descartar_outra_uc=lambda pdf: arquivar_outra_uc(banco, instalacao, pdf)[0],
                    diagnostico=diag,
                )
            else:
                nome = receber_pdf(
                    perfil, p.entrada, cancelar, informar,
                    salvar_pdf_capturado,
                    dados=dados, trocar=trocar, rota=rota, mostrar=mostrar,
                    credenciais=lambda: banco.ler_acesso_light_efetivo(instalacao["id_condominio"]),
                    codigo=instalacao["codigo"], referencia=p.referencia,
                    aceitar_padding=banco.uc_pode_usar_formato_light(iid, instalacao["codigo"]),
                    sessao_compartilhada=sessao, nome_cliente=instalacao["nome"],
                    headless=p.headless, diagnostico=diag, ia_chave=banco.ler_gemini(),
                    janela_meses=p.janela_meses,
                    ao_descartar_outra_uc=lambda pdf: arquivar_outra_uc(banco, instalacao, pdf)[0],
                    meses_ja_vinculados=banco.meses_anexados_superlogica(iid),
                    outras_abertas_out=outras_abertas_encontradas,
                )
            aviso_v = ""
            if vencidas_encontradas:
                lista_v = ", ".join(f"{r[5:7]}/{r[:4]}" for r in dict.fromkeys(vencidas_encontradas))
                aviso_v += f" · Atenção: vencida(s) em aberto ({lista_v})"
            if outras_abertas_encontradas:
                unicas_o = list(dict.fromkeys(outras_abertas_encontradas))
                lista_o = "; ".join(unicas_o[:4])
                if len(unicas_o) > 4:
                    lista_o += "…"
                rot_o = "1 outra fatura" if len(unicas_o) == 1 else f"{len(unicas_o)} outras faturas"
                aviso_v += f" · Atenção: também há {rot_o} em aberto na Light ({lista_o})"
            estado, msg = "salva", f"Fatura salva em {nome}{aviso_v}"
            diag("concluida", estado=estado)
        except EmDia as situacao:
            try:
                if cancelar.is_set():
                    raise Falha("Captura cancelada.")
                nome = arquivar_em_dia(banco, instalacao, p.referencia, situacao.uc)
                diag("concluida", estado="em_dia")
                return "em_dia", f"Em dia. Comprovante salvo em {nome}"
            except (Falha, OSError, sqlite3.Error):
                estado, msg = "falhou", "A consulta terminou sem gravar o comprovante."
        except Falha as exc:
            estado, msg = "falhou", str(exc)
        except (OSError, ImportError):
            estado, msg = "falhou", "Confira as dependências e a permissão de escrita na pasta de faturas."
        except Exception as exc:
            diag("erro_interno", tipo=type(exc).__name__)
            estado, msg = "falhou", "A captura falhou. Verifique o arquivo ou tente importar o PDF."
        if estado == "falhou" and cancelar.is_set():
            estado, msg = "cancelada", "Captura cancelada."
        diag("encerrada", estado=estado, motivo=msg)
        try:
            banco.registrar_consulta(iid, p.referencia, estado, msg)
        except (OSError, sqlite3.Error):
            return "falhou", "Não foi possível registrar o resultado da consulta no banco."
        return estado, msg

    @app.post("/api/captura", status_code=202)
    def iniciar_captura(p: Captura):
        validar_mes(p.referencia)
        instalacao = banco.instalacao_para_captura(p.id_instalacao)

        def informar(msg):
            with trava_captura:
                captura.update(mensagem=msg)

        def rota(entrada, tem_outra):
            with trava_captura:
                captura.update(entrada=entrada, outra_entrada=tem_outra)

        def executar_captura():
            resultado, msg = capturar(p, instalacao, Path(caminho).parent / "edge-light",
                                cancelar_captura, trocar_acesso, informar, rota)
            with trava_captura:
                captura.update(ativo=False, erro=resultado in ("falhou", "cancelada"), mensagem=msg,
                               outra_entrada=False)

        with trava_captura:
            if captura["ativo"] or any(item["status"]["estado"] in ("fila", "andamento") for item in lote.values()):
                raise Falha("Já existe uma captura em andamento. Aguarde a conclusão.")
            cancelar_captura.clear()
            trocar_acesso.clear()
            captura.update(ativo=True, erro=False, mensagem="Abrindo o Edge para a Light…",
                           entrada=None, outra_entrada=False)
            Thread(target=executar_captura, daemon=True).start()
        return {"ok": True}

    @app.post("/api/captura/cancelar")
    def interromper_captura():
        cancelar_captura.set()
        return {"ok": True}

    @app.post("/api/captura/trocar")
    def mudar_acesso():
        with trava_captura:
            if not captura["ativo"] or not captura["outra_entrada"]:
                raise Falha("Não há outro acesso disponível nesta captura.")
            captura.update(outra_entrada=False, mensagem="Abrindo outro caminho na Light…")
            trocar_acesso.set()
        return {"ok": True}

    @app.get("/api/lote")
    def andamento_lote():
        with trava_captura:
            return [item["status"].copy() for item in lote.values()]

    @app.post("/api/lote/limpar")
    def limpar_lote():
        with trava_captura:
            if any(item["status"]["estado"] in ("fila", "andamento") for item in lote.values()):
                raise Falha("Aguarde ou cancele o lote em andamento antes de limpar a fila.")
            lote.clear()
        return {"ok": True}

    @app.post("/api/ciclo/resetar")
    def resetar_ciclo(dados: ResetCiclo):
        validar_mes(dados.mes)
        with trava_captura:
            if captura["ativo"] or any(item["status"]["estado"] in ("fila", "andamento") for item in lote.values()):
                raise Falha("Aguarde ou cancele a captura em andamento antes de resetar o ciclo.")
            lote.clear()
            captura.update(ativo=False, mensagem="", erro=False, entrada=None, outra_entrada=False)
        pasta = banco.resetar_ciclo(dados.mes)
        resumo = resetar_pasta_para_mes(pasta, dados.mes)
        return {"ok": True, **resumo}

    @app.post("/api/lote", status_code=202)
    def iniciar_lote(p: LoteCaptura):
        validar_mes(p.referencia)
        brutas = [banco.instalacao_para_captura(iid) for iid in dict.fromkeys(p.instalacoes)]
        # Agrupar UCs do mesmo condomínio mantendo a ordem de primeira aparição.
        ordem_condos = list(dict.fromkeys(i["id_condominio"] for i in brutas))
        instalacoes = [i for cid in ordem_condos for i in brutas if i["id_condominio"] == cid]

        def executar_item(item, perfil, sessao, cache_dados):
            status = item["status"]
            with trava_captura:
                if item["cancelar"].is_set():
                    return
                status.update(estado="andamento", mensagem="Preparando a consulta na aba da Light…")

            def informar(msg):
                with trava_captura:
                    status["mensagem"] = msg

            def rota(entrada, tem_outra):
                with trava_captura:
                    status.update(outra_entrada=tem_outra, tentativas=(*status["tentativas"], entrada))

            estado, msg = capturar(p, item["instalacao"], perfil, item["cancelar"],
                                  item["trocar"], informar, rota, item["mostrar"], sessao, cache_dados)
            with trava_captura:
                status.update(estado=estado, mensagem=msg, outra_entrada=False)

        def executar_lote(itens):
            cache_dados = {}
            perfil = Path(caminho).parent / "edge-light"
            # Pula imediatamente itens cujo PDF válido já existe na pasta física (sem abrir o Edge à toa).
            pendentes_portal = []
            for item in itens:
                if item["cancelar"].is_set():
                    continue
                existente = pdf_local_na_pasta(item["instalacao"], p.referencia, aceitar_vencimento=p.janela_meses)
                if existente is not None:
                    arq_local, comp_local, venc_local, sha_local = existente
                    iid = item["instalacao"]["id"]
                    try:
                        banco.registrar_fatura(iid, comp_local, venc_local.isoformat(), arq_local, sha_local)
                    except (OSError, sqlite3.Error):
                        pass
                    with trava_captura:
                        item["status"].update(
                            estado="salva",
                            mensagem=f"PDF já salvo na pasta local: {arq_local.name} (consulta pulada).",
                            outra_entrada=False,
                        )
                    continue
                pendentes_portal.append(item)
            if not pendentes_portal:
                return
            if p.entrada == "infosimples_cep":
                for indice, item in enumerate(pendentes_portal):
                    if indice > 0 and not item["cancelar"].is_set():
                        item["cancelar"].wait(0.4)
                    executar_item(item, perfil, None, cache_dados)
                return
            try:
                perfil.mkdir(parents=True, exist_ok=True)
                with abrir_edge(perfil, headless=p.headless) as sessao:
                    for indice, item in enumerate(pendentes_portal):
                        if indice > 0 and INTERVALO_LOTE > 0 and not item["cancelar"].is_set():
                            item["cancelar"].wait(INTERVALO_LOTE)
                        executar_item(item, perfil, sessao, cache_dados)
            except (OSError, Falha, ImportError) as exc:
                msg = str(exc) if isinstance(exc, Falha) else "Não foi possível abrir a sessão do Edge."
                with trava_captura:
                    pendentes = [i["status"] for i in itens if i["status"]["estado"] in ("fila", "andamento")]
                for status in pendentes:
                    try:
                        banco.registrar_consulta(status["id"], p.referencia, "falhou", msg)
                    except (OSError, sqlite3.Error):
                        pass
                    with trava_captura:
                        if status["estado"] in ("fila", "andamento"):
                            status.update(estado="falhou", mensagem=msg, outra_entrada=False)

        with trava_captura:
            if captura["ativo"]:
                raise Falha("Já existe uma captura individual em andamento.")
            if any(item["status"]["estado"] in ("fila", "andamento") for item in lote.values()):
                raise Falha("Já existe um lote de faturas em andamento.")
            lote.clear()
            for i in instalacoes:
                lote[i["id"]] = {
                    "instalacao": i, "cancelar": Event(), "trocar": Event(), "mostrar": Event(),
                    "status": dict(id=i["id"], nome=i["nome"], uc=i["original"], referencia=p.referencia,
                                   estado="fila", mensagem="Aguardando a consulta anterior.",
                                   outra_entrada=False, tentativas=()),
                }
            Thread(target=executar_lote, args=(list(lote.values()),), daemon=True).start()
        return {"ok": True}

    @app.post("/api/lote/{iid}/{acao}")
    def controlar_lote(iid: int, acao: Literal["cancelar", "trocar", "mostrar"]):
        with trava_captura:
            item = lote.get(iid)
            if not item:
                raise Falha("Instalação ausente do lote.")
            status = item["status"]
            if acao == "cancelar" and status["estado"] in ("fila", "andamento"):
                item["cancelar"].set()
                if status["estado"] == "fila":
                    status.update(estado="cancelada", mensagem="Captura cancelada.")
                    banco.registrar_consulta(iid, status["referencia"], status["estado"], status["mensagem"])
            elif status["estado"] == "andamento" and not item["cancelar"].is_set():
                if acao == "trocar":
                    if not status["outra_entrada"]:
                        raise Falha("Não há outro acesso disponível nesta captura.")
                    status.update(outra_entrada=False, mensagem="Abrindo outro caminho na Light…")
                item[acao].set()
            else:
                raise Falha("A captura não está disponível para esta ação.")
        return {"ok": True}

    @app.post("/api/faturas/{iid}")
    async def importar_pdf(iid: int, referencia: str, request: Request):
        from starlette.concurrency import run_in_threadpool

        validar_mes(referencia)
        conteudo = bytearray()
        async for bloco in request.stream():
            if len(conteudo) + len(bloco) > MAX_PDF:
                raise Falha("Escolha um PDF de até 15 MB.")
            conteudo.extend(bloco)

        def importar():
            with trava_captura:
                if captura["ativo"]:
                    raise Falha("Cancele a captura pelo Edge antes de importar um PDF.")
                instalacao = banco.instalacao_para_captura(iid)
                return arquivar(banco, instalacao, referencia, bytes(conteudo))

        return {"arquivo": await run_in_threadpool(importar)}

    def abrir_arquivo(linha, tipo):
        from hashlib import file_digest

        if linha:
            caminho_pdf = Path(linha["arquivo"])
            try:
                with caminho_pdf.open("rb") as arquivo:
                    if file_digest(arquivo, "sha256").hexdigest() == linha["sha256"]:
                        return FileResponse(caminho_pdf, media_type=tipo,
                                            filename=caminho_pdf.name, content_disposition_type="inline")
            except OSError:
                pass
        raise Falha("O arquivo arquivado não foi encontrado ou foi alterado.")

    @app.get("/api/faturas/{iid}")
    def abrir_pdf(iid: int, referencia: str | None = None):
        if referencia is not None:
            validar_mes(referencia)
        return abrir_arquivo(banco.ultima_fatura(iid, referencia), "application/pdf")

    @app.get("/api/comprovantes/{iid}")
    def abrir_comprovante(iid: int, referencia: str | None = None):
        if referencia is not None:
            validar_mes(referencia)
        return abrir_arquivo(banco.comprovante_em_dia(iid, referencia), "text/plain")

    app.mount("/web", StaticFiles(directory=WEB))
    return app
