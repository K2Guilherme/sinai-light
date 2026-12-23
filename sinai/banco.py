from contextlib import contextmanager
from datetime import date, datetime
from hashlib import file_digest
from pathlib import Path
import sqlite3
from uuid import uuid4

from . import cofre
from .faturas import pdf_local_na_pasta
from .superlogica import Falha, alvos, codigo, mes


class Banco:
    def __init__(self, caminho):
        self.caminho = Path(caminho)
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        with self.conexao() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(Path(__file__).with_name("esquema.sql").read_text(encoding="utf8"))
            db.executemany("INSERT OR IGNORE INTO configuracoes VALUES (?,?)", [
                ("ciclo", mes(date.today())), ("pasta", str(self.caminho.parent.parent / "Faturas"))
            ])

    @contextmanager
    def conexao(self):
        db = sqlite3.connect(self.caminho, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def segredos(self, **valores):
        with self.conexao() as db:
            for chave, texto in valores.items():
                if chave not in ("app_token", "access_token", "gemini"):
                    raise Falha("Serviço inválido.")
                if texto:
                    db.execute("INSERT OR REPLACE INTO configuracoes VALUES (?,?)", (chave, cofre.proteger(texto)))
                else:
                    db.execute("DELETE FROM configuracoes WHERE chave=?", (chave,))

    def tokens(self):
        with self.conexao() as db:
            itens = db.execute("SELECT chave,valor FROM configuracoes WHERE chave IN ('app_token','access_token')")
            return {k: cofre.revelar(v) for k, v in itens}

    def ler_gemini(self):
        with self.conexao() as db:
            linha = db.execute("SELECT valor FROM configuracoes WHERE chave='gemini'").fetchone()
        return cofre.revelar(linha["valor"]) if linha else None

    def instalacao_para_captura(self, iid):
        with self.conexao() as db:
            linha = db.execute("""
                SELECT i.*, c.nome, c.cnpj, cfg.valor AS pasta,
                       COALESCE(a.pedir_sindico, 0) AS pedir_sindico,
                       COALESCE(a.observacao, '') AS observacao_sindico,
                       COALESCE(dl.cnpj, '') AS cnpj_despesa,
                       COALESCE(dl.cpf, '') AS cpf_despesa,
                       COALESCE(dl.cep, '') AS cep_despesa
                FROM instalacoes i JOIN condominios c USING(id_condominio)
                JOIN configuracoes cfg ON cfg.chave='pasta'
                LEFT JOIN avisos_condominio a USING(id_condominio)
                LEFT JOIN dados_light_despesa dl USING(id_condominio)
                WHERE i.id=? AND c.ativo=1
            """, (iid,)).fetchone()
            if linha is None:
                raise Falha("Instalação inexistente ou inativa.")
            dados = dict(linha)
            if dados["cnpj"]:
                qtd = db.execute(
                    "SELECT count(*) FROM condominios WHERE ativo=1 AND cnpj=?", (dados["cnpj"],)
                ).fetchone()[0]
                dados["cnpj_compartilhado"] = qtd > 1
            else:
                dados["cnpj_compartilhado"] = False
            dados["pedir_sindico"] = bool(dados["pedir_sindico"])
        return dados

    def tem_acesso_light(self, cid):
        with self.conexao() as db:
            return db.execute("SELECT 1 FROM acessos_light WHERE id_condominio=?", (cid,)).fetchone() is not None

    def salvar_acesso_light(self, cid, usuario, senha):
        with self.conexao() as db:
            db.execute("INSERT OR REPLACE INTO acessos_light VALUES (?,?,?)",
                       (cid, cofre.proteger(usuario), cofre.proteger(senha)))

    def remover_acesso_light(self, cid):
        with self.conexao() as db:
            db.execute("DELETE FROM acessos_light WHERE id_condominio=?", (cid,))

    def ler_acesso_light(self, cid):
        with self.conexao() as db:
            linha = db.execute("SELECT usuario,senha FROM acessos_light WHERE id_condominio=?", (cid,)).fetchone()
        return (cofre.revelar(linha["usuario"]), cofre.revelar(linha["senha"])) if linha else None

    def tem_acesso_light_padrao(self):
        with self.conexao() as db:
            qtd = db.execute(
                "SELECT count(*) FROM configuracoes WHERE chave IN ('light_usuario_padrao','light_senha_padrao')"
            ).fetchone()[0]
        return qtd == 2

    def salvar_acesso_light_padrao(self, usuario, senha):
        with self.conexao() as db:
            db.executemany("INSERT OR REPLACE INTO configuracoes VALUES (?,?)", [
                ("light_usuario_padrao", cofre.proteger(usuario)),
                ("light_senha_padrao", cofre.proteger(senha)),
            ])

    def remover_acesso_light_padrao(self):
        with self.conexao() as db:
            db.execute("DELETE FROM configuracoes WHERE chave IN ('light_usuario_padrao','light_senha_padrao')")

    def ler_acesso_light_padrao(self):
        with self.conexao() as db:
            itens = dict(db.execute(
                "SELECT chave,valor FROM configuracoes WHERE chave IN ('light_usuario_padrao','light_senha_padrao')"
            ).fetchall())
        if len(itens) != 2:
            return None
        return (cofre.revelar(itens["light_usuario_padrao"]), cofre.revelar(itens["light_senha_padrao"]))

    def ler_acesso_light_efetivo(self, cid):
        return self.ler_acesso_light(cid) or self.ler_acesso_light_padrao()

    def registrar_fatura(self, iid, competencia, vencimento, arquivo, resumo):
        dados = (iid, competencia, vencimento, str(arquivo), resumo)
        with self.conexao() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                INSERT INTO historico_faturas(id_instalacao,competencia,vencimento,arquivo,sha256)
                SELECT ?,?,?,?,? WHERE NOT EXISTS (
                    SELECT 1 FROM historico_faturas
                    WHERE id_instalacao=? AND competencia=? AND vencimento=? AND arquivo=? AND sha256=?
                )
            """, (*dados, *dados))
            db.execute("""
                INSERT OR REPLACE INTO ultima_captura
                (id_instalacao,estado,mensagem,instante,competencia,vencimento,arquivo)
                VALUES (?,'baixada','PDF validado',CURRENT_TIMESTAMP,?,?,?)
            """, dados[:4])

    def ultima_fatura(self, iid, referencia=None):
        with self.conexao() as db:
            if referencia:
                return db.execute("""
                    SELECT arquivo, sha256 FROM historico_faturas
                    WHERE id_instalacao=? AND competencia=?
                    ORDER BY id DESC LIMIT 1
                """, (iid, referencia)).fetchone()
            return db.execute("""
                SELECT h.arquivo, h.sha256 FROM historico_faturas h
                JOIN ultima_captura u USING(id_instalacao, arquivo, competencia, vencimento)
                WHERE h.id_instalacao=? AND u.estado='baixada'
                ORDER BY h.id DESC LIMIT 1
            """, (iid,)).fetchone()

    def registrar_consulta(self, iid, referencia, estado, mensagem, arquivo=None, resumo=None):
        with self.conexao() as db:
            db.execute("""
                INSERT INTO consultas_light(id_instalacao,referencia,estado,mensagem,arquivo,sha256)
                VALUES (?,?,?,?,?,?)
            """, (iid, referencia, estado, mensagem, str(arquivo) if arquivo else None, resumo))
            if estado == "em_dia":
                db.execute("""
                    INSERT OR REPLACE INTO ultima_captura
                    (id_instalacao,estado,mensagem,instante,competencia,arquivo)
                    VALUES (?,?,?,CURRENT_TIMESTAMP,?,?)
                """, (iid, estado, mensagem, referencia, str(arquivo)))

    def comprovante_em_dia(self, iid, referencia=None):
        with self.conexao() as db:
            return db.execute("""
                SELECT arquivo,sha256 FROM consultas_light
                WHERE id_instalacao=? AND estado='em_dia'
                AND (? IS NULL OR referencia=?) ORDER BY id DESC LIMIT 1
            """, (iid, referencia, referencia)).fetchone()

    def resetar_ciclo(self, mes_alvo):
        with self.conexao() as db:
            pasta = db.execute("SELECT valor FROM configuracoes WHERE chave='pasta'").fetchone()[0]
            db.execute("DELETE FROM ultima_captura")
            db.execute("INSERT OR REPLACE INTO configuracoes VALUES('ciclo',?)", (mes_alvo,))
        return Path(pasta)

    def uc_pode_usar_formato_light(self, iid, codigo):
        with self.conexao() as db:
            pares = db.execute("""
                SELECT i.id FROM instalacoes i JOIN condominios c USING(id_condominio)
                WHERE c.ativo=1 AND ltrim(i.codigo,'0')=ltrim(?,'0')
            """, (codigo,)).fetchall()
        return len(pares) == 1 and pares[0]["id"] == iid

    def meses_anexados_superlogica(self, iid):
        """Retorna meses (AAAA-MM) onde todas as despesas Light desta UC estão anexadas ou pagas."""
        with self.conexao() as db:
            inst = db.execute("SELECT id_condominio, codigo FROM instalacoes WHERE id=?", (iid,)).fetchone()
            if not inst:
                return set()
            linhas = db.execute("""
                SELECT competencia, vencimento, anexo, paga FROM despesas
                WHERE id_condominio=? AND codigo=?
            """, (inst["id_condominio"], inst["codigo"])).fetchall()
        anexados = set()
        pendentes = set()
        for r in linhas:
            alvo = anexados if (r["anexo"] == 1 or r["paga"] == 1) else pendentes
            if r["competencia"]:
                alvo.add(r["competencia"][:7])
            if r["vencimento"] and len(r["vencimento"]) >= 7:
                alvo.add(r["vencimento"][:7])
        return anexados - pendentes

    @staticmethod
    def inserir(db, cid, original, origem):
        uc = codigo(original)
        db.execute("""INSERT OR IGNORE INTO instalacoes(id_condominio,codigo,original,origem)
                      VALUES(?,?,?,?)""", (cid, uc, original, origem))
        iid = db.execute("SELECT id FROM instalacoes WHERE id_condominio=? AND codigo=?", (cid, uc)).fetchone()[0]
        if cid.isdecimal():
            db.execute("INSERT OR IGNORE INTO vinculos_superlogica VALUES(?,?)", (iid, cid))
        return iid

    def manual(self, nome, cid, original, cnpj):
        with self.conexao() as db:
            if cid:
                if not db.execute("SELECT 1 FROM condominios WHERE id_condominio=? AND ativo=1", (cid,)).fetchone():
                    raise Falha("Condomínio inexistente ou inativo.")
            elif nome.strip():
                cid = "local-" + uuid4().hex
                db.execute("INSERT INTO condominios VALUES(?,?,?,'manual',1)", (cid, nome.strip(), cnpj))
            else:
                raise Falha("Escolha um condomínio ou informe o nome.")
            return self.inserir(db, cid, original.strip(), "manual")

    def importar(self, condos, despesas, inicio, fim):
        with self.conexao() as db:
            db.execute("UPDATE condominios SET ativo=0 WHERE origem='superlogica'")
            avisos = {}
            for cid, tupla in condos.items():
                nome, cnpj, codigos = tupla[0], tupla[1], tupla[2]
                aviso_cond = tupla[3] if len(tupla) > 3 else ""
                if aviso_cond:
                    avisos[cid] = aviso_cond
                db.execute("""INSERT INTO condominios VALUES(?,?,?,'superlogica',1)
                              ON CONFLICT(id_condominio) DO UPDATE SET
                              nome=excluded.nome, cnpj=excluded.cnpj, ativo=1""", (cid, nome, cnpj))
                for original in codigos.values():
                    self.inserir(db, cid, original, "cadastro")
            db.execute("DELETE FROM despesas WHERE substr(vencimento,1,7) BETWEEN ? AND ?", (inicio, fim))
            acessos_desp = {}
            for d in despesas:
                cid_d = d["id_condominio"]
                if d.get("pedir_sindico") and cid_d not in avisos:
                    avisos[cid_d] = d["pedir_sindico"]
                ac = d.get("acesso_light") or {}
                if any(ac.get(k) for k in ("cnpj", "cpf", "cep", "senha")):
                    atual_ac = acessos_desp.setdefault(cid_d, {"cnpj": "", "cpf": "", "cep": "", "senha": ""})
                    for k in ("cnpj", "cpf", "cep", "senha"):
                        if ac.get(k) and not atual_ac[k]:
                            atual_ac[k] = ac[k]
                if d["codigo"]:
                    self.inserir(db, cid_d, d["original"], "despesa")
                db.execute("""INSERT OR REPLACE INTO despesas VALUES
                    (:id_condominio,:id_despesa,:parcela,:codigo,:vencimento,:competencia,:paga,:anexo,:motivo)""", d)
            for cid, obs in avisos.items():
                db.execute("INSERT OR REPLACE INTO avisos_condominio VALUES(?,1,?)", (cid, obs))
            for cid, ac in acessos_desp.items():
                if ac["cnpj"] or ac["cpf"] or ac["cep"]:
                    db.execute("INSERT OR REPLACE INTO dados_light_despesa VALUES(?,?,?,?)",
                               (cid, ac["cnpj"], ac["cpf"], ac["cep"]))
                if ac["senha"] and (ac["cpf"] or ac["cnpj"]):
                    usuario = ac["cpf"] or ac["cnpj"]
                    db.execute("INSERT OR IGNORE INTO acessos_light VALUES(?,?,?)",
                               (cid, cofre.proteger(usuario), cofre.proteger(ac["senha"])))
            db.execute("INSERT OR REPLACE INTO configuracoes VALUES('sincronizacao',?)",
                       (f"{datetime.now():%d/%m/%Y %H:%M} · {inicio} a {fim}",))
            atual = inicio
            instante = datetime.now().strftime("%d/%m/%Y %H:%M")
            while atual <= fim:
                db.execute("INSERT OR REPLACE INTO configuracoes VALUES(?,?)", ("mes_" + atual, instante))
                atual = mes(date.fromisoformat(atual + "-01"), 1)

    def painel(self, periodo):
        with self.conexao() as db:
            db.execute("BEGIN")
            cfg = dict(db.execute("SELECT chave,valor FROM configuracoes"))
            condos = [dict(r) for r in db.execute("SELECT * FROM condominios WHERE ativo=1 ORDER BY nome,id_condominio")]
            instalacoes = [dict(r) for r in db.execute("""
                SELECT i.*, c.nome, c.cnpj, u.estado AS captura, u.competencia AS ref_capturada,
                       u.arquivo AS arquivo_captura,
                       COALESCE(a.pedir_sindico, 0) AS pedir_sindico,
                       COALESCE(a.observacao, '') AS observacao_sindico,
                       count(*) OVER(PARTITION BY codigo) AS usos
                FROM instalacoes i JOIN condominios c USING(id_condominio)
                LEFT JOIN ultima_captura u ON u.id_instalacao=i.id
                LEFT JOIN avisos_condominio a USING(id_condominio)
                WHERE c.ativo=1 ORDER BY c.nome,i.codigo""")]
            despesas = [dict(r) for r in db.execute("""
                SELECT d.*, c.nome FROM despesas d JOIN condominios c USING(id_condominio)
                WHERE c.ativo=1 ORDER BY vencimento DESC""")]
            historico = [dict(r) for r in db.execute("""
                SELECT id_instalacao,competencia,arquivo,sha256 FROM historico_faturas
                WHERE lower(arquivo) LIKE '%.pdf'""")]
        cnpj_counts = {}
        for c in condos:
            if c.get("cnpj"):
                cnpj_counts[c["cnpj"]] = cnpj_counts.get(c["cnpj"], 0) + 1
        por_uc = {}
        diagnosticos = []
        for d in despesas:
            if d["motivo"] or d["anexo"] is None or not d["competencia"]:
                if d["vencimento"][:7] == periodo:
                    diagnosticos.append(dict(d, motivo=d["motivo"] or (
                        "Anexo não informado" if d["anexo"] is None else "Referência não identificada")))
            if d["codigo"]:
                por_uc.setdefault((d["id_condominio"], d["codigo"]), []).append(d)
        for item in instalacoes:
            arq_cap = item.pop("arquivo_captura", None)
            if item.get("captura") in ("baixada", "em_dia") and (not arq_cap or not Path(arq_cap).is_file()):
                item["captura"] = None
                item["ref_capturada"] = None
            itens = por_uc.get((item["id_condominio"], item["codigo"]), [])
            competencia = max((d["competencia"] for d in itens if d["paga"] and d["competencia"]), default=None)
            item["referencias"] = alvos(competencia, date.today())
            item["ultima_paga"] = competencia
            item["sem_anexo"] = any(d["anexo"] == 0 and d["vencimento"][:7] == periodo for d in itens)
            item["pedir_sindico"] = bool(item.get("pedir_sindico"))
            item["cnpj_compartilhado"] = bool(item.get("cnpj") and cnpj_counts.get(item["cnpj"], 0) > 1)
            item["pular"] = {}
            item["revisar"] = item.pop("usos") > 1
            for ref in item["referencias"]:
                correspondentes = [d for d in itens if d["competencia"] == ref]
                if correspondentes and all(d["anexo"] == 1 for d in correspondentes):
                    item["pular"][ref] = "Anexo no Superlógica"
                elif pdf_valido(historico, item["id"], ref) or pdf_local_na_pasta(
                    {**item, "pasta": cfg["pasta"]}, ref
                ):
                    item["pular"][ref] = "PDF local verificado"
        return dict(condominios=condos, instalacoes=instalacoes, diagnosticos=diagnosticos,
                    superlogica="app_token" in cfg and "access_token" in cfg, gemini="gemini" in cfg,
                    ciclo=cfg["ciclo"], pasta=cfg["pasta"], sincronizacao=cfg.get("sincronizacao"),
                    atualizado_em=cfg.get("mes_" + periodo))


def pdf_valido(historico, iid, ref):
    for r in historico:
        if r["id_instalacao"] == iid and r["competencia"] == ref:
            try:
                with open(r["arquivo"], "rb") as f:
                    if file_digest(f, "sha256").hexdigest() == r["sha256"]:
                        return True
            except OSError:
                continue
    return False
