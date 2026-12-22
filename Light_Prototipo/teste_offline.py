"""Teste offline do executor com objetos simulados e PDF real criado para teste."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from teste_integracao import pdf
from light import execute, BASE, Pending

class Row:
    def __init__(self,text,button): self.text=text; self.button=button
    def is_visible(self): return True
    def inner_text(self): return self.text
    def locator(self,selector): return self.button

def loc():
    x=Mock();x.first=x;x.count.return_value=1;x.all.return_value=[];return x

def main():
    inputs={"#doc":loc(),"#cep":loc()}
    wrong,right=loc(),loc()
    rows=loc();rows.count.return_value=2
    rows.nth.side_effect=[Row("987654321 12/2025",wrong),Row("123456789 12/2025",right)]*2
    page=Mock();page.url=BASE+"/publica"
    page.locator.side_effect=lambda s: inputs.get(s,rows if s=="tbody > tr" else loc())
    context=Mock();context.new_page.return_value=page
    browser=Mock();browser.new_context.return_value=context
    capture=Mock();page.expect_download.return_value=capture
    capture.__enter__=Mock(return_value=capture)
    capture.__exit__=Mock(return_value=False)
    download=Mock();capture.value=download
    row={"uc":"123456789","documento":"00000000000000","cep":"00000000"}
    flow={"url":BASE+"/publica","passos":[{"acao":"preencher","seletor":"#doc","campo":"documento"},{"acao":"preencher","seletor":"#cep","campo":"cep"},{"acao":"baixar_linha","linhas":"tbody > tr","seletor":"button","por":"ambos"}]}
    with TemporaryDirectory() as td:
        out=Path(td)/"teste.pdf"
        download.save_as.side_effect=lambda p: Path(p).write_bytes(pdf("123456789","12/2025"))
        assert execute(browser,flow,row,"12/2025","publica",lambda:{},out,1000)=="PDF_VALIDADO"
        assert out.exists();right.click.assert_called_once();wrong.click.assert_not_called()
        assert inputs["#doc"].fill.call_args.args==("00000000000000",)
        out.unlink()
        download.save_as.side_effect=lambda p: Path(p).write_bytes(pdf("987654321","12/2025"))
        try: execute(browser,flow,row,"12/2025","publica",lambda:{},out,1000);raise AssertionError("PDF incorreto aceito")
        except Pending as e: assert str(e)=="PDF_UC_OU_REFERENCIA_NAO_CONFIRMADA"
        assert not out.exists() and not out.with_suffix(".part").exists()
        assert context.close.call_count==2
    print("Teste offline OK: seleção da linha correta, PDF real válido, rejeição e limpeza.")
if __name__=="__main__": main()
