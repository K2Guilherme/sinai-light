from datetime import date
from contextlib import nullcontext
import hashlib
from pathlib import Path
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx

from sinai.app import criar, ORIGEM
from sinai.cofre import proteger, revelar
from sinai.ia import (
    analisar_bloqueio_tela, desambiguar_cliente, inspecionar_tela_visual,
    interpretar_tela_portal, sanitizar_texto,
)
from sinai.portal import (
    EmDia, caminhos_acesso, interpretar_faturas, janela_referencias,
    nome_corresponde, palavra_distintiva_condominio, uc_corresponde,
    url_light_segura, valor_usuario_confere,
)
from sinai.superlogica import (
    alvos, anexo, coletar, dados_cadastrais, despesa, detectar_pedir_sindico,
    extrair_acesso_despesa, Falha, identificar, paginas,
)


def cond(cid):
    return {"id_condominio_cond": cid, "st_nome_cond": "Edifício Teste", "st_cnpj_cond": "igual"}


def conta(i=1, **kwargs):
    return {"id_despesa_des": i, "st_nome_con": "Light", "dt_vencimento_pdes": "12/07/2026",
            "apropriacao": [{"st_complemento_apro": "UC: 000123456789012 REF 11/2026"}],
            "arquivos": [], **kwargs}


class Leitura(unittest.TestCase):
    def test_em_dia_exige_uc_periodo_livre_e_sem_debitos(self):
        dados = {"uc": "000123456789012", "periodo": "", "status": "Em Aberto (0)",
                 "emDia": True, "cartoes": []}
        resultado = interpretar_faturas(dados)
        self.assertTrue(resultado.em_dia)
        self.assertFalse(uc_corresponde("123456789012", resultado.uc))
        self.assertTrue(uc_corresponde("123456789012", resultado.uc, aceitar_padding=True))
        self.assertFalse(uc_corresponde("123456789013", resultado.uc, aceitar_padding=True))
        for mudanca in ({"periodo": "12/2026"}, {"status": "Em Aberto (1)"}, {"emDia": False},
                        {"uc": ""}, {"cartoes": ["Ref: Nov/2026"]}):
            self.assertIsNone(interpretar_faturas(dict(dados, **mudanca)))
        em_aberto = interpretar_faturas(dict(
            dados, status="Em Aberto (2)", emDia=False,
            cartoes=["Venc: 28/12/2026\nRef: Dez/2026\nA vencer", "Venc: 07/12/2026\nRef: Nov/2026\nVencida"],
        ))
        self.assertEqual(em_aberto.referencias, ("2026-12", "2026-11"))
        self.assertEqual(em_aberto.vencidas, ("2026-11",))
        self.assertFalse(em_aberto.em_dia)
        segunda_via_sem_uc = interpretar_faturas(dict(
            dados, uc="", periodo="Período mensal", status="Em Aberto (1)", emDia=False,
            cartoes=["Venc: 11/01/2027\nRef: Dez/2026\nA vencer\nR$ 315,60"],
        ))
        self.assertIsNotNone(segunda_via_sem_uc)
        self.assertEqual(segunda_via_sem_uc.uc, "")
        self.assertEqual(segunda_via_sem_uc.referencias, ("2026-12",))
        self.assertIn("12/2026", segunda_via_sem_uc.detalhes[0])
        self.assertIn("R$ 315,60", segunda_via_sem_uc.detalhes[0])
        self.assertEqual(janela_referencias("2026-12", False), ("2026-12",))
        self.assertEqual(janela_referencias("2026-12", True), ("2026-12", "2026-11", "2027-01"))
        self.assertEqual(janela_referencias("2026-01", True), ("2026-01", "2025-12", "2026-02"))
        self.assertTrue(valor_usuario_confere("12.345.678/0001-90", "12345678000190"))

    def test_url_light_segura_e_nomes_abreviados(self):
        self.assertTrue(url_light_segura("https://agenciavirtual.light.com.br/Portal/Inicio.aspx"))
        self.assertFalse(url_light_segura("https://agenciavirtual.light.com.br.evil.test/"))
        self.assertFalse(url_light_segura("http://agenciavirtual.light.com.br/Portal/Login.aspx"))
        self.assertFalse(url_light_segura("https://user:pass@agenciavirtual.light.com.br/"))
        self.assertTrue(nome_corresponde("CONDOMINIO DO EDIFICIO AZTECA", "CD ED AZTECA"))
        self.assertTrue(nome_corresponde("CONDOMINIO DO EDIFICIO CACIQUE (Av. Brás de Pina 1421)", "CD ED CACIQUE"))
        self.assertEqual(palavra_distintiva_condominio("CONDOMINIO DO EDIFICIO CRISTIANE (IRAJÁ)"), "cristiane")
        self.assertTrue(nome_corresponde("Cond. Edif. Solar Joaçaba", "RESIDENCIAL SOLAR JOACABA"))
        self.assertFalse(nome_corresponde("EDIFICIO AZTECA", "EDIFICIO VOLTA"))

    def test_ia_gemini_sanitizacao_e_desambiguacao(self):
        limpo = sanitizar_texto("CNPJ 12.345.678/0001-90 email teste@sinai.com.br")
        self.assertNotIn("12.345.678", limpo)
        self.assertNotIn("teste@sinai.com.br", limpo)

        def mock_ia(req):
            return httpx.Response(200, json={
                "candidates": [{"content": {"parts": [{"text": '{"indice": 1}'}]}}]
            })

        idx = desambiguar_cliente(
            "chave-teste", "CONDOMINIO DO EDIFICIO AZTECA",
            ["BELA TOP LTDA", "CD ED AZTECA"], transporte=httpx.MockTransport(mock_ia),
        )
        self.assertEqual(idx, 1)

        def mock_tela(req):
            return httpx.Response(200, json={
                "candidates": [{"content": {"parts": [{"text": '{"categoria": "erro_dados", "resumo": "CEP não confere com o CNPJ."}'}]}}]
            })

        analise = interpretar_tela_portal("chave-teste", "Dados de autenticação inválidos.", transporte=httpx.MockTransport(mock_tela))
        self.assertEqual(analise["categoria"], "erro_dados")

        def mock_bloqueio_proibido(req):
            return httpx.Response(200, json={
                "candidates": [{"content": {"parts": [{"text": '{"acao": "clicar_texto", "texto": "Desvincular cliente", "motivo": "teste"}'}]}}]
            })

        self.assertIsNone(analisar_bloqueio_tela("chave-teste", b"\x89PNG", ["Desvincular cliente"], "teste", transporte=httpx.MockTransport(mock_bloqueio_proibido)))

        def mock_visao(req):
            return httpx.Response(200, json={
                "candidates": [{"content": {"parts": [{"text": '{"estado": "bloqueado", "acao": "clicar_texto", "texto": "NÃO, OBRIGADA", "motivo": "Pesquisa na frente"}'}]}}]
            })

        visao = inspecionar_tela_visual("chave-teste", b"\x89PNG", ["NÃO, OBRIGADA"], "central", transporte=httpx.MockTransport(mock_visao))
        self.assertEqual(visao["estado"], "bloqueado")
        self.assertEqual(visao["texto"], "NÃO, OBRIGADA")

    def test_superlogica_regras_agua_referencia_e_liquidacao(self):
        item = despesa(conta(
            apropriacao=[{"st_complemento_apro": "UC: 000123456789012 NOV/2026"}],
            st_status_des="Liquidada",
            st_link_anexo="https://cdn.local/fatura.pdf",
            arquivos=None,
        ), "3")
        self.assertEqual(item["competencia"], "2026-11")
        self.assertTrue(item["paga"])
        self.assertTrue(item["anexo"])
        self.assertTrue(detectar_pedir_sindico({"st_observacao_des": "Pedir fatura da Light direto ao síndico"}))
        self.assertEqual(detectar_pedir_sindico({"st_observacao_cond": "Início do síndico profissional Sinai 01/2026"}), "")

    def test_extrair_uc_explicita_e_credenciais_da_descricao(self):
        linha = "cod. instalacao: 4123456 / cod.cliente: 9876543 / cpf: 123.456.789-01 / cep: 21210-674 / senha: Segredo123 uc: 1.234.567.059-12"
        item = despesa(conta(apropriacao=[{"st_complemento_apro": linha}]), "3")
        self.assertEqual(item["codigo"], "123456705912")
        self.assertEqual(item["motivo"], "")
        ac = item["acesso_light"]
        self.assertEqual(ac["cpf"], "12345678901")
        self.assertEqual(ac["cep"], "21210674")
        self.assertEqual(ac["senha"], "Segredo123")
        self.assertEqual(extrair_acesso_despesa({"st_descricao_des": "CNPJ 60.444.437/0001-46"})["cnpj"], "")
        ac_ponto = extrair_acesso_despesa({
            "st_complemento_apro": "Cód.instal.: 411353309 / CEP: 21.210-360 CPF.025.557.527-06 UC: 1.131.472.059-00"
        })
        self.assertEqual(ac_ponto["cpf"], "02555752706")
        self.assertEqual(ac_ponto["cep"], "21210360")

    def test_ordem_de_acesso_light(self):
        self.assertEqual(caminhos_acesso("automatico", {"cnpj": "123", "cep": "123"}),
                         ["segunda_via", "login"])
        self.assertEqual(caminhos_acesso("automatico", {"cnpj": "123", "cpf": "123", "cep": "123"}),
                         ["segunda_via", "segunda_via_cpf", "login"])
        self.assertEqual(caminhos_acesso("automatico", {"cpf": "123"}), ["login", "segunda_via"])
        self.assertEqual(caminhos_acesso("segunda_via", {}), ["segunda_via", "login"])

    def test_cadastro_condominio_com_cnpj_no_campo_cpf(self):
        self.assertEqual(dados_cadastrais({
            "st_cnpj_cond": "", "st_cpf_cond": "12.345.678/0001-90", "st_cep_cond": "01234-567",
        }), {"cnpj": "12345678000190", "cpf": "", "cep": "01234567"})
        self.assertEqual(dados_cadastrais({"st_cpf_cond": "012.345.678-90"})["cpf"], "01234567890")
        self.assertEqual(dados_cadastrais({"st_cep_cond": "00000-000"})["cep"], "")

    def test_dpapi(self):
        valor = "exemplo-teste-ç"
        blob = proteger(valor)
        self.assertNotIn(valor.encode(), blob)
        self.assertEqual(revelar(blob), valor)
        with self.assertRaises(OSError):
            revelar(blob[:15])

    def test_referencia_e_vencimento(self):
        item = despesa(conta(), "3")
        self.assertEqual(item["codigo"], "000123456789012")
        self.assertEqual(item["competencia"], "2026-11")
        self.assertEqual(item["vencimento"], "2026-12-07")
        self.assertFalse(item["anexo"])
        self.assertFalse(item["paga"])

    def test_cadastro(self):
        r = identificar({"st_observacao_cond": "Light UC 1.234.567.890-11\nÁgua UC 9876543"}, True)
        self.assertEqual(list(r[2]), ["123456789011"])
        self.assertEqual(list(identificar({"uc_light": "0000012345"}, True)[2]), ["0000012345"])
        self.assertEqual(identificar({"nome": "LIGHT 60.444.437/0001-46"}, True)[2], {})

    def test_ambiguos(self):
        self.assertIn("Mais de um", despesa(conta(apropriacao=[], descricao="UC 123456 e UC 987654"), "1")["motivo"])
        self.assertIsNone(despesa(conta(apropriacao=[], st_documento_des="202611"), "1")["codigo"])
        self.assertIsNone(despesa(conta(st_nome_con="Energia elétrica"), "1")["codigo"])
        self.assertIsNone(despesa(conta(st_nome_con="Água"), "1"))

    def test_anexos(self):
        self.assertIsNone(anexo({}))
        self.assertIsNone(anexo({"arquivos": None}))
        self.assertTrue(anexo({"arquivos": [{"id_arquivo_arq": 9}]}))
        self.assertFalse(anexo({"fl_anexo_pdes": "0"}))
        self.assertTrue(anexo({"id_arquivo_arq": "80", "arquivos": []}))

    def test_virada(self):
        self.assertEqual(alvos("2026-12", date.today()), ["2027-01"])
        self.assertEqual(alvos(None, date(2026, 1, 1)), ["2025-12", "2026-01", "2026-02"])

    def test_repeticao(self):
        def mock(req):
            return httpx.Response(200, json=[cond(1)])
        with httpx.Client(transport=httpx.MockTransport(mock), base_url="https://teste.local/") as client:
            with self.assertRaisesRegex(Falha, "repetida"):
                list(paginas(client, "condominios/get", {}, Event()))

    def test_cancelada(self):
        e = Event()
        e.set()
        with self.assertRaisesRegex(Falha, "cancelada"):
            coletar(None, "2026-01", "2026-02", e, print)

    def test_500_condominios_paginas_curtas(self):
        def mock(req):
            n = int(req.url.params["pagina"])
            inicio = (n-1)*23
            return httpx.Response(200, json=[cond(i+1) for i in range(inicio,min(500,inicio+23))])
        with httpx.Client(transport=httpx.MockTransport(mock), base_url="https://teste.local/") as client:
            rows = list(paginas(client, "condominios/get", {}, Event()))
            self.assertEqual(len(rows),500)
            self.assertEqual(rows[-1]["id_condominio_cond"],500)

    def test_sem_rotulo_nao_importa_documento(self):
        for texto in ("Light 12345678901", "Light CPF 123.456.789-01", "Light NF 1234567890"):
            self.assertFalse(identificar({"st_observacao_cond":texto},True)[2])

    def test_ignora_outra_concessionaria_com_anexo_light(self):
        obj = {
            "id_despesa_des": 81308,
            "st_nome_con": "AGUAS DO RIO  4 SPE S.A.",
            "st_descricao_cont": "Agua-Esgoto",
            "dt_vencimento_pdes": "01/01/2027",
            "apropriacao": [{"st_complemento_apro": "Mat.: 400393358-2/ CPF: 046.715.117-20"}],
            "arquivos": [{"st_nome_arq": "LIGHT ANTONIO"}],
        }
        self.assertIsNone(despesa(obj, "138"))

    def test_ignora_falso_energia_mas_preserva_energia_eletrica(self):
        for conta_desc in ("Obras", "Eletricista"):
            obj = {
                "id_despesa_des": 80139,
                "st_nome_con": "Elite Energia Ltda",
                "st_descricao_cont": conta_desc,
                "dt_vencimento_pdes": "12/08/2026",
                "apropriacao": [{"st_complemento_apro": "sinal"}],
                "arquivos": [{"st_nome_arq": "OP-2026-003718-COMPLETO"}],
            }
            self.assertIsNone(despesa(obj, "49"))
        reembolso = {
            "id_despesa_des": 79797,
            "st_nome_con": "Kátia Duarte Pinheiro",
            "st_descricao_cont": "Energia Elétrica",
            "dt_vencimento_pdes": "11/10/2026",
            "apropriacao": [{"st_complemento_apro": "reembolso da fatura"}],
            "arquivos": [{"st_nome_arq": "Comprovante"}],
        }
        d = despesa(reembolso, "7")
        self.assertIsNotNone(d)
        self.assertEqual(d["motivo"], "Energia sem fornecedor Light confirmado")


class Local(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.reqs = []
        self.falhar = False
        self.app = criar(Path(self.tmp.name) / "teste.sqlite3", httpx.MockTransport(self.mock))
        p_intervalo = patch("sinai.app.INTERVALO_LOTE", 0)
        p_intervalo.start()
        self.addCleanup(p_intervalo.stop)
        self.cli = TestClient(self.app, base_url=ORIGEM, headers={"X-Sinai": "local"})
        self.addCleanup(self.cli.close)
        self.banco = self.app.state.banco

    def mock(self, req):
        self.reqs.append(req)
        n = int(req.url.params["pagina"])
        if req.url.path.endswith("condominios/get"):
            return httpx.Response(200, json=[cond(n)] if n <= 2 else [])
        if self.falhar:
            return httpx.Response(403, text="teste-privado")
        itens = [conta(fl_liquidado_pdes=1), conta(2, apropriacao=[])]
        return httpx.Response(200, json=itens if n == 1 and req.url.params["idCondominio"] == "1" else [])

    def painel(self, periodo="2026-12"):
        return self.cli.get("/api/painel?mes="+periodo).json()

    def sync(self):
        r = self.cli.post("/api/sincronizar", json={"inicio":"2026-11","fim":"2026-12"})
        self.assertEqual(r.status_code, 202, r.text)
        for _ in range(100):
            s = self.cli.get("/api/sincronizar").json()
            if not s["ativo"]:
                return s
            time.sleep(.01)
        self.fail("Sincronização não terminou")

    def test_tabelas(self):
        with self.banco.conexao() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_segredos(self):
        token = "teste-privado"
        self.assertEqual(self.cli.post("/api/superlogica", json={"app_token":token,"access_token":token}).status_code, 200)
        self.cli.post("/api/gemini", json={"chave":token})
        self.assertNotIn(token, str(self.painel()))
        self.assertTrue(self.painel()["gemini"])
        self.assertNotIn(token.encode(), self.banco.caminho.read_bytes())
        self.assertNotIn(token,self.cli.post("/api/superlogica",json={"app_token":token}).text)
        self.assertEqual(self.banco.tokens()["access_token"], token)
        self.cli.delete("/api/superlogica")
        self.cli.delete("/api/gemini")
        self.assertFalse(self.painel()["gemini"])
        self.assertEqual(self.banco.tokens(), {})

    def test_cofre_light_por_condominio(self):
        self.cli.post("/api/instalacoes", json={"nome": "Teste", "codigo": "123456"})
        painel = self.painel()
        iid = painel["instalacoes"][0]["id"]
        cid = painel["condominios"][0]["id_condominio"]
        segunda = self.cli.post("/api/instalacoes", json={"id_condominio": cid, "codigo": "123457"}).json()["id"]
        outra = self.cli.post("/api/instalacoes", json={"nome": "Outro", "codigo": "123456"}).json()["id"]
        rota = f"/api/light/acesso/{iid}"
        credenciais = {"usuario": "exemplo@local.test", "senha": " exemplo-privado ç "}
        self.assertEqual(self.cli.post(rota, json=credenciais).json(), {"salvo": True})
        self.assertEqual(self.cli.get(f"/api/light/acesso/{segunda}").json(), {"salvo": True})
        self.assertEqual(self.cli.get(f"/api/light/acesso/{outra}").json(), {"salvo": False})
        self.assertEqual(self.banco.ler_acesso_light(cid), tuple(credenciais.values()))
        self.assertEqual(self.cli.get(rota).json(), {"salvo": True})
        with self.banco.conexao() as db:
            linha = db.execute("SELECT usuario,senha FROM acessos_light").fetchone()
            for cifra, valor in zip(linha, credenciais.values()):
                self.assertIsInstance(cifra, bytes)
                self.assertNotIn(valor.encode(), cifra)
        self.assertEqual(self.cli.delete(rota).json(), {"salvo": False})
        self.assertIsNone(self.banco.ler_acesso_light(cid))
        self.assertEqual(self.cli.post("/api/light/acesso-padrao", json={"usuario": "sinai@local.test", "senha": "mestra"}).json(), {"salvo": True})
        self.assertEqual(self.banco.ler_acesso_light_efetivo(cid), ("sinai@local.test", "mestra"))
        self.assertEqual(self.cli.delete("/api/light/acesso-padrao").json(), {"salvo": False})
        self.assertIsNone(self.banco.ler_acesso_light_efetivo(cid))

    def test_lote_executa_uma_por_vez_na_mesma_sessao(self):
        ids = [
            self.cli.post("/api/instalacoes", json={"nome": f"Teste {i}", "codigo": str(123450+i)}).json()["id"]
            for i in range(4)
        ]
        liberar = Event()
        perfis = []
        sessoes = []
        sessao = object()

        def portal(perfil, *args, **kwargs):
            perfis.append(perfil)
            sessoes.append(kwargs["sessao_compartilhada"])
            if not liberar.wait(5):
                raise Falha("Tempo de teste esgotado.")
            return "Fatura.pdf"

        def aguardar(condicao):
            limite = time.monotonic() + 5
            while time.monotonic() < limite:
                itens = self.cli.get("/api/lote").json()
                if condicao(itens):
                    return itens
                time.sleep(.02)
            self.fail("O lote não atingiu o estado esperado.")

        with patch("sinai.app.receber_pdf", side_effect=portal), patch("sinai.app.abrir_edge", return_value=nullcontext(sessao)):
            try:
                resposta = self.cli.post("/api/lote", json={"instalacoes": ids + ids[:1], "referencia": "2026-12"})
                self.assertEqual(resposta.status_code, 202, resposta.text)
                estados = aguardar(lambda itens: len(perfis) == 1)
                self.assertEqual([item["estado"] for item in estados], ["andamento"] + ["fila"] * 3)
                self.assertEqual(self.cli.post(f"/api/lote/{ids[3]}/cancelar").status_code, 200)
            finally:
                liberar.set()
                estados = aguardar(lambda itens: all(i["estado"] in ("salva", "cancelada", "falhou") for i in itens))
            self.assertEqual([item["estado"] for item in estados], ["salva"] * 3 + ["cancelada"])
            self.assertEqual(len(set(perfis)), 1)
            self.assertEqual(sessoes, [sessao] * 3)

    def test_lote_em_dia_grava_txt_antes_da_proxima_uc(self):
        ids = [
            self.cli.post("/api/instalacoes", json={"nome": f"Teste {i}", "codigo": str(123450+i)}).json()["id"]
            for i in range(4)
        ]
        with self.banco.conexao() as db:
            db.execute("UPDATE configuracoes SET valor=? WHERE chave='pasta'",
                       (str(Path(self.tmp.name) / "Faturas"),))
        proximo = Event()
        liberar = Event()
        verificados = []

        def portal(perfil, *args, codigo, **kwargs):
            if codigo == "123450":
                raise EmDia("000000000123450")
            if codigo == "123451":
                verificados.append(self.banco.comprovante_em_dia(ids[0], "2026-12") is not None)
                proximo.set()
            if not liberar.wait(5):
                raise Falha("Tempo de teste esgotado.")
            raise Falha("Fatura indisponível.")

        with patch("sinai.app.receber_pdf", side_effect=portal), patch("sinai.app.abrir_edge", return_value=nullcontext(object())):
            try:
                r = self.cli.post("/api/lote", json={"instalacoes": ids, "referencia": "2026-12"})
                self.assertEqual(r.status_code, 202, r.text)
                self.assertTrue(proximo.wait(5))
                self.assertEqual(verificados, [True])
                comprovante = self.cli.get(f"/api/comprovantes/{ids[0]}?referencia=2026-12")
                self.assertEqual(comprovante.status_code, 200)
                self.assertIn("000000000123450", comprovante.text)
                self.assertIn("Em Aberto (0)", comprovante.text)
            finally:
                liberar.set()
                for _ in range(100):
                    if all(i["estado"] in ("em_dia", "falhou") for i in self.cli.get("/api/lote").json()):
                        break
                    time.sleep(.02)
                else:
                    self.fail("O lote não encerrou todas as consultas.")
        registros = list((Path(self.tmp.name) / "Faturas").rglob("*.*"))
        self.assertEqual(len(registros), 1)
        self.assertTrue(registros[0].name.endswith("EM DIA.txt"))

    def test_lote_agrupa_por_condominio_e_reusa_perfil(self):
        c1_uc1 = self.cli.post("/api/instalacoes", json={"nome": "Cond Alpha", "codigo": "100001"}).json()["id"]
        cid1 = self.painel()["condominios"][0]["id_condominio"]
        c2_uc1 = self.cli.post("/api/instalacoes", json={"nome": "Cond Beta", "codigo": "200001"}).json()["id"]
        c1_uc2 = self.cli.post("/api/instalacoes", json={"id_condominio": cid1, "codigo": "100002"}).json()["id"]
        ordem = []
        perfis = []

        def portal(perfil, *args, codigo, **kwargs):
            ordem.append(codigo)
            perfis.append(perfil)
            return "Fatura.pdf"

        with patch("sinai.app.receber_pdf", side_effect=portal), patch("sinai.app.abrir_edge", return_value=nullcontext(object())):
            r = self.cli.post("/api/lote", json={"instalacoes": [c1_uc1, c2_uc1, c1_uc2], "referencia": "2026-12", "headless": True})
            self.assertEqual(r.status_code, 202, r.text)
            for _ in range(100):
                if all(i["estado"] == "salva" for i in self.cli.get("/api/lote").json()):
                    break
                time.sleep(.02)
            else:
                self.fail("O lote agrupado não terminou.")
        self.assertEqual(ordem, ["100001", "100002", "200001"])
        self.assertEqual(len(set(perfis)), 1)
        self.assertEqual(perfis[0].name, "edge-light")

    def test_cnpj_compartilhado_e_pedir_sindico_no_painel(self):
        self.banco.importar(
            {
                "1": ("Cond A", "29970000000100", {"111111": "111111"}, ""),
                "2": ("Cond B", "29970000000100", {"222222": "222222"}, "Pedir fatura da Light ao síndico"),
            },
            [], "2026-12", "2026-12",
        )
        p = self.painel("2026-12")
        por_nome = {i["nome"]: i for i in p["instalacoes"]}
        self.assertTrue(por_nome["Cond A"]["cnpj_compartilhado"])
        self.assertTrue(por_nome["Cond B"]["cnpj_compartilhado"])
        self.assertFalse(por_nome["Cond A"]["pedir_sindico"])
        self.assertTrue(por_nome["Cond B"]["pedir_sindico"])

        linha = "cod.inst: 4123456 / cpf: 123.456.789-01 / cep: 21210-674 / senha: SenhaSindico99 uc: 1.234.567.059-12"
        d = despesa(conta(apropriacao=[{"st_complemento_apro": linha}]), "1")
        self.banco.importar({"1": ("Cond A", "29970000000100", {})}, [d], "2026-12", "2026-12")
        self.assertEqual(self.banco.ler_acesso_light("1"), ("12345678901", "SenhaSindico99"))
        inst = self.banco.instalacao_para_captura(self.painel("2026-12")["instalacoes"][0]["id"])
        self.assertEqual(inst["cpf_despesa"], "12345678901")
        self.assertEqual(inst["cep_despesa"], "21210674")

    def test_resetar_ciclo_move_para_historico_e_limpa_fila(self):
        pasta = Path(self.tmp.name) / "Faturas" / "Cond Alpha"
        pasta.mkdir(parents=True)
        antigo = pasta / "Cond Alpha - REF 11-2026 - VENC 10-12-2026 - 123456.pdf"
        atual = pasta / "Cond Alpha - REF 12-2026 - VENC 10-01-2027 - 123456.pdf"
        antigo.write_bytes(b"%PDF-1.4 antigo")
        atual.write_bytes(b"%PDF-1.4 atual")
        with self.banco.conexao() as db:
            db.execute("UPDATE configuracoes SET valor=? WHERE chave='pasta'", (str(Path(self.tmp.name) / "Faturas"),))
        r = self.cli.post("/api/ciclo/resetar", json={"mes": "2026-12"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["arquivados"], 1)
        self.assertEqual(r.json()["mantidos"], 1)
        self.assertTrue(atual.exists())
        self.assertFalse(antigo.exists())
        self.assertTrue((pasta / "Historico" / "2026-11" / antigo.name).exists())
        self.assertEqual(self.cli.post("/api/lote/limpar").status_code, 200)

    def test_validar_antes_de_salvar(self):
        chaves = {"app_token": "app-local", "access_token": "acesso-local"}
        r = self.cli.post("/api/superlogica", json=chaves)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([req.url.path for req in self.reqs],
                         ["/v2/condor/condominios/get", "/v2/condor/despesas/index"])
        for req in self.reqs:
            self.assertEqual(req.method, "GET")
            self.assertEqual(req.headers["Content-Type"], "application/json")
            self.assertEqual(req.url.params["itensPorPagina"], "1")
            self.assertEqual(req.url.params["pagina"], "1")
            for k, v in chaves.items():
                self.assertEqual(req.headers[k], v)
                self.assertNotIn(v, str(req.url))
        self.assertEqual(self.painel()["condominios"], [])
        self.assertIsNone(self.painel()["sincronizacao"])
        self.falhar = True
        r = self.cli.post("/api/superlogica", json=dict(chaves, access_token="novo"))
        self.assertEqual(r.status_code, 400)
        self.assertIn("403", r.text)
        self.assertIn("despesas/index", r.text)
        self.assertNotIn("teste-privado", r.text)
        self.assertEqual(self.banco.tokens(), chaves)

    def test_validar_sem_despesas(self):
        def mock(req):
            if req.url.path.endswith("/get"):
                return httpx.Response(200, json={"ID_CONDOMINIO_COND": "12", "ST_NOME_COND": "Exemplo"})
            return httpx.Response(200, json=[])
        app = criar(self.banco.caminho, httpx.MockTransport(mock))
        with TestClient(app, base_url=ORIGEM, headers={"X-Sinai": "local"}) as cli:
            r = cli.post("/api/superlogica", json={"app_token": "app", "access_token": "token"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(self.painel()["superlogica"])

    def test_falhas_na_conexao_nao_salvam_tokens(self):
        def mock(req):
            if isinstance(resposta, Exception):
                raise resposta
            return resposta
        app = criar(self.banco.caminho, httpx.MockTransport(mock))
        with TestClient(app, base_url=ORIGEM, headers={"X-Sinai": "local"}) as cli:
            for resposta, mensagem in [
                (httpx.Response(401, text="HEADER app_token is invalid. privado"), "App Token"),
                (httpx.Response(401, text="access_token privado"), "Access Token"),
                (httpx.Response(429), "429"),
                (httpx.Response(200, text="<html>privado</html>"), "JSON"),
                (httpx.Response(200, json={"erro": "privado", "dados": []}), "recusou"),
                (httpx.Response(200, json=[]), "Nenhum condomínio"),
                (httpx.ReadTimeout("privado"), "Tempo esgotado"),
                (httpx.ConnectError("privado"), "rede"),
            ]:
                with self.subTest(mensagem=mensagem):
                    r = cli.post("/api/superlogica", json={"app_token": "app", "access_token": "privado"})
                    self.assertEqual(r.status_code, 400)
                    self.assertIn(mensagem, r.text)
                    self.assertNotIn("privado", r.text)
                    self.assertEqual(self.banco.tokens(), {})

    def test_web(self):
        r = self.cli.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("default-src 'self'", r.headers["content-security-policy"])
        self.assertEqual(self.cli.get("/", headers={"host":"falso.local"}).status_code, 403)
        self.assertEqual(self.cli.post("/api/cancelar", headers={"origin":"https://falso.local"}).status_code,403)
        self.assertEqual(self.cli.get("/api/painel?mes=2026-13").status_code,400)
        self.assertEqual(self.cli.post("/api/sincronizar", json={"inicio":"2026-11","fim":"2026-12"}).status_code,400)
        self.assertEqual(self.cli.get("/dados/sinai_light.sqlite3").status_code,404)

    def test_manual(self):
        url = "/api/instalacoes"
        self.assertEqual(self.cli.post(url,json={"nome":"A","codigo":"x"}).status_code,400)
        self.assertEqual(self.painel()["condominios"], [])
        self.cli.post(url,json={"nome":"Teste","codigo":"001.234-56"})
        cid = self.painel()["condominios"][0]["id_condominio"]
        self.cli.post(url,json={"id_condominio":cid,"codigo":"00123456"})
        self.assertEqual(len(self.painel()["instalacoes"]),1)
        self.cli.post(url,json={"nome":"Teste","codigo":"00123456"})
        self.assertTrue(all(i["revisar"] for i in self.painel()["instalacoes"]))

    def test_integracao(self):
        self.banco.segredos(app_token="app",access_token="teste-privado")
        s = self.sync()
        self.assertFalse(s["erro"],s)
        self.assertEqual(len(self.reqs),6)
        self.assertTrue(all(r.method == "GET" and r.url.host == "api.superlogica.net" for r in self.reqs))
        self.assertEqual(self.reqs[0].headers["app_token"], "app")
        self.assertEqual(self.reqs[-1].url.params["dtFim"], "12/31/2026")
        self.assertEqual(self.reqs[-1].url.params["filtrarpor"], "vencimento")
        p = self.painel()
        self.assertEqual(len(p["condominios"]),2)
        self.assertTrue(p["atualizado_em"])
        self.assertIsNone(self.painel("2027-01")["atualizado_em"])
        self.assertEqual(len(p["diagnosticos"]),1)
        self.assertEqual(p["instalacoes"][0]["referencias"],["2026-12"])
        self.assertTrue(p["instalacoes"][0]["sem_anexo"])
        self.assertFalse(self.painel("2026-11")["instalacoes"][0]["sem_anexo"])
        self.sync()
        self.assertEqual(len(self.painel()["instalacoes"]),1)
        self.falhar = True
        s = self.sync()
        self.assertTrue(s["erro"])
        self.assertNotIn("teste-privado",str(s))
        self.assertEqual(self.painel()["instalacoes"],p["instalacoes"])

    def test_pular(self):
        itens = [despesa(conta(fl_liquidado_pdes="1"), "1"),
                 despesa(conta(2,dt_competencia_des="12/01/2026",arquivos=[1]), "1")]
        def importar():
            self.banco.importar({"1":("Teste","",{})}, itens, "2026-12","2026-12")
        importar()
        uc = self.painel()["instalacoes"][0]
        self.assertEqual(uc["pular"], {"2026-12":"Anexo no Superlógica"})
        itens[1]["anexo"] = None
        importar()
        f = Path(self.tmp.name) / "teste.pdf"
        f.write_bytes(b"teste local")
        with self.banco.conexao() as db:
            db.execute("INSERT INTO historico_faturas(id_instalacao,competencia,arquivo,sha256) VALUES(?,?,?,?)",
                       (uc["id"],"2026-12",str(f),hashlib.sha256(f.read_bytes()).hexdigest()))
        self.assertIn("2026-12",self.painel()["instalacoes"][0]["pular"])
        f.write_bytes(b"alterado")
        self.assertFalse(self.painel()["instalacoes"][0]["pular"])

    def test_rollback_cache(self):
        self.banco.importar({"1":("Antes","",{})}, [], "2026-12","2026-12")
        with self.assertRaises(Falha):
            self.banco.importar({"2":("Depois","",{"erro":"abc"})}, [], "2026-12","2026-12")
        self.assertEqual(self.painel()["condominios"][0]["nome"], "Antes")

    def test_pular_pdf_ja_salvo_na_pasta_fisica(self):
        from time import sleep

        self.banco.importar({"1": ("Edificio Teste Pasta", "", {})}, [despesa(conta(fl_liquidado_pdes="1"), "1")], "2026-12", "2026-12")
        uc = self.painel()["instalacoes"][0]
        pasta_cond = Path(self.painel()["pasta"]) / "Edificio Teste Pasta"
        pasta_cond.mkdir(parents=True, exist_ok=True)
        arq = pasta_cond / "fatura_manual.pdf"
        arq.write_bytes(b"%PDF-1.4 manual")
        with patch("sinai.faturas.ler_pdf", return_value=(uc["codigo"], "2026-12", date(2027, 1, 5))), \
             patch("sinai.app.abrir_edge", side_effect=AssertionError("Não deveria abrir Edge")):
            self.assertEqual(self.painel()["instalacoes"][0]["pular"].get("2026-12"), "PDF local verificado")
            r = self.cli.post("/api/lote", json={"instalacoes": [uc["id"]], "referencia": "2026-12"})
            self.assertEqual(r.status_code, 202)
            for _ in range(40):
                itens = self.cli.get("/api/lote").json()
                if itens and itens[0]["estado"] == "salva":
                    break
                sleep(0.05)
            self.assertEqual(itens[0]["estado"], "salva")
            self.assertIn("consulta pulada", itens[0]["mensagem"])
            # Também pula ao buscar 01/2027 com janela_meses=True pois o vencimento do PDF local é 05/01/2027.
            r2 = self.cli.post("/api/lote", json={"instalacoes": [uc["id"]], "referencia": "2027-01", "janela_meses": True})
            self.assertEqual(r2.status_code, 202)
            for _ in range(40):
                itens2 = self.cli.get("/api/lote").json()
                if itens2 and itens2[0]["estado"] == "salva":
                    break
                sleep(0.05)
            self.assertEqual(itens2[0]["estado"], "salva")
            self.assertIn("consulta pulada", itens2[0]["mensagem"])

    def test_meses_anexados_nao_bloqueia_mes_com_despesa_sem_anexo(self):
        d_dez = despesa(conta(1, dt_vencimento_pdes="12/15/2026", dt_competencia_des="12/01/2026",
                              apropriacao=[{"st_complemento_apro": "UC: 113126205979"}], arquivos=[{"id_arquivo_arq": 1}]), "160")
        d_jan_anex = despesa(conta(2, dt_vencimento_pdes="01/04/2027",
                                   apropriacao=[{"st_complemento_apro": "UC: 113126205979"}], arquivos=[{"id_arquivo_arq": 2}]), "160")
        d_jan_sem = despesa(conta(3, dt_vencimento_pdes="01/24/2027",
                                  apropriacao=[{"st_complemento_apro": "UC: 113126205979"}], arquivos=[]), "160")
        self.banco.importar({"160": ("Solar do Carmo", "", {})}, [d_dez, d_jan_anex, d_jan_sem], "2026-12", "2027-01")
        iid = self.painel("2027-01")["instalacoes"][0]["id"]
        meses = self.banco.meses_anexados_superlogica(iid)
        self.assertIn("2026-12", meses)
        self.assertNotIn("2027-01", meses)

    def test_painel_limpa_captura_quando_arquivo_nao_existe(self):
        self.banco.importar({"1": ("Edificio Teste", "", {"123456": "123456"})}, [], "2026-12", "2026-12")
        iid = self.painel("2026-12")["instalacoes"][0]["id"]
        inexistente = Path(self.tmp.name) / "nao_existe.pdf"
        self.banco.registrar_fatura(iid, "2026-12", "2027-01-05", inexistente, "a" * 64)
        item = self.painel("2026-12")["instalacoes"][0]
        self.assertIsNone(item["captura"])
        self.assertIsNone(item["ref_capturada"])
        self.assertNotIn("arquivo_captura", item)
        inexistente.write_bytes(b"%PDF-1.4 ok")
        item_ok = self.painel("2026-12")["instalacoes"][0]
        self.assertEqual(item_ok["captura"], "baixada")
        self.assertEqual(item_ok["ref_capturada"], "2026-12")

    def test_lote_avisa_outras_faturas_em_aberto_na_light(self):
        iid = self.cli.post("/api/instalacoes", json={"nome": "Cond Aviso", "codigo": "123456"}).json()["id"]

        def portal(perfil, *args, outras_abertas_out=None, **kwargs):
            if outras_abertas_out is not None:
                outras_abertas_out.append("12/2026 (venc. 31/12/2026, R$ 416,82)")
            return "Fatura.pdf"

        with patch("sinai.app.receber_pdf", side_effect=portal), patch("sinai.app.abrir_edge", return_value=nullcontext(object())):
            r = self.cli.post("/api/lote", json={"instalacoes": [iid], "referencia": "2027-01"})
            self.assertEqual(r.status_code, 202, r.text)
            for _ in range(100):
                itens = self.cli.get("/api/lote").json()
                if itens and itens[0]["estado"] == "salva":
                    break
                time.sleep(0.02)
            else:
                self.fail("Lote não concluiu.")
        self.assertIn("Atenção: também há 1 outra fatura em aberto na Light", itens[0]["mensagem"])
        self.assertIn("R$ 416,82", itens[0]["mensagem"])
