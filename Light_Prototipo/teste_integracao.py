"""Teste com Edge/Chromium e servidor simulado por interceptação de rotas.
Não conecta ao portal real, nem usa credenciais reais.
Requer reportlab (somente teste), pypdf e playwright.
"""
from io import BytesIO
import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright
from reportlab.pdfgen.canvas import Canvas
from light import execute, Pending, BASE, ready

def pdf(uc, target):
    buf=BytesIO()
    c=Canvas(buf);c.drawString(70,750,"Unidade consumidora: "+uc)
    c.drawString(70,730,"Referencia: "+target);c.save()
    return buf.getvalue()

def main():
    row={"uc":"123456789","documento":"00000000000000","cep":"00000000","id_condominio":"TESTE"}
    target="12/2025"
    public=BASE+"/publica"
    linked=BASE+"/portal/Login.aspx"
    html="""<form method='post' action='/portal/Inicio.aspx'>
    <label>Documento<input id='doc' name='doc'></label>
    <label>CEP<input id='cep' name='cep'></label>
    <table><tbody><tr><td>987654321</td><td>12/2025</td><td><button id='wrong'>Baixar</button></td></tr>
    <tr><td>123456789</td><td>12/2025</td><td><button id='right'>Baixar</button></td></tr></tbody></table></form>"""
    flow={"url":public,"passos":[{"acao":"preencher","seletor":"#doc","campo":"documento"},{"acao":"preencher","seletor":"#cep","campo":"cep"},{"acao":"baixar_linha","linhas":"tbody > tr","seletor":"button","por":"ambos"}]}
    assert ready(flow)
    with sync_playwright() as p:
        import shutil
        executable=shutil.which("chromium") or shutil.which("google-chrome")
        kwargs={"executable_path":executable} if executable else {"channel":"msedge"}
        browser=p.chromium.launch(headless=True,**kwargs)
        class BrowserSim:
            wrong=False
            def new_context(self,**kwargs):
                ctx=browser.new_context(**kwargs)
                def route(r):
                    req=r.request
                    if req.method=="POST" and req.url.endswith("/portal/Inicio.aspx"):
                        r.fulfill(status=200,headers={"Content-Type":"application/pdf","Content-Disposition":"attachment; filename=test.pdf"},body=pdf("000000000" if self.wrong else row["uc"],target))
                    else: r.fulfill(status=200,content_type="text/html",body=html)
                ctx.route(BASE+"/**",route)
                return ctx
        sim=BrowserSim()
        try:
            with tempfile.TemporaryDirectory() as td:
                out=Path(td)/"teste.pdf"
                status=execute(sim,flow,row,target,"publica",lambda:{},out,10000)
                assert status.startswith("PDF_VALIDADO") and out.exists()
                out.unlink()
                sim.wrong=True
                try:
                    execute(sim,flow,row,target,"publica",lambda:{},out,10000)
                    raise AssertionError("PDF incorreto aceito")
                except Pending as e: assert str(e)=="PDF_UC_OU_REFERENCIA_NAO_CONFIRMADA"
                assert not out.exists() and not out.with_suffix(".part").exists()
                print("Integração simulada OK: POST, anexo em segundo plano, UC/ref e rejeição de PDF incorreto.")
        finally: browser.close()
if __name__=="__main__": main()
