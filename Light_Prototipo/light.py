"""Light: protótipo local Playwright, entrada CSV, calibração assistida."""
import argparse
import csv
import datetime as dt
import getpass
import hashlib
import json
import re
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

BASE = "https://agenciavirtual.light.com.br"
HOST = "agenciavirtual.light.com.br"
LINKED = BASE + "/portal/Clientes_Vinculados.aspx"
FIELDS = {"documento", "cep", "uc", "referencia", "login", "senha", "tipo_documento"}
MONTHS = "janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro".split()
class Pending(Exception): pass

def digits(s): return re.sub(r"\D", "", str(s or ""))
def fold(s): return "".join(c for c in unicodedata.normalize("NFKD", str(s)) if not unicodedata.combining(c)).lower()
def ref(s):
    m = re.fullmatch(r"(0[1-9]|1[0-2])/(20\d{2})", str(s or "").strip())
    if not m: raise Pending("REFERENCIA_INVALIDA")
    return int(m[2]), int(m[1])

def next_ref(s):
    y,m = ref(s)
    if m == 12: y,m = y+1,1
    else: m += 1
    return f"{m:02d}/{y}"

def route_ok(url):
    try:
        u=urlsplit(url)
        return u.scheme=="https" and u.hostname==HOST and u.port in (None,443) and not u.username and not u.password
    except ValueError: return False

def safe_url(url):
    if not route_ok(url): raise Pending("DOMINIO_NAO_AUTORIZADO")
    parts=urlsplit(url)
    if parts.query or parts.fragment: raise Pending("URL_CONFIG_COM_PARAMETROS")
    return BASE + (parts.path or "/")

def yes(s): return fold(s).strip() in ("sim","true","1","yes")

def plan(row):
    rule=fold(row.get("regra") or "normal").strip()
    target=(row.get("referencia_alvo") or "").strip()
    if not target: target=next_ref(row.get("ultima_ref_paga"))
    year,month=ref(target)
    if (year,month) > (dt.date.today().year,dt.date.today().month):
        raise Pending("REFERENCIA_FUTURA")
    if yes(row.get("ja_anexada")): return target, []
    if rule in ("sindico","solicitar_sindico"): return target, ["sindico"]
    if rule not in ("normal","vinculados","somente_vinculados"): raise Pending("REGRA_NAO_MAPEADA")
    uc=digits(row.get("uc"))
    if not uc: raise Pending("UC_AUSENTE")
    doc,cep=digits(row.get("documento")),digits(row.get("cep"))
    public=len(doc) in (11,14) and len(cep)==8 and rule=="normal"
    return target, (["publica","vinculados"] if public else ["vinculados"])

def ref_pattern(target):
    year,month=ref(target)
    short=str(year)[2:]
    return rf"(?<!\d)(?:0?{month}\s*[/.-]\s*(?:{year}|{short})|(?:{MONTHS[month-1]}|{MONTHS[month-1][:3]})\s*(?:de\s*|[/.-]\s*)?(?:{year}|{short})|{year}\s*[-/]\s*{month:02d})(?!\d)"

def uc_pattern(uc):
    return r"(?<!\d)" + r"[.\-\s]*".join(map(re.escape, digits(uc))) + r"(?!\d)"

def text_checks(text,uc,target):
    t=fold(text)
    # Exige proximidade com os rótulos, não apenas coincidência de números no documento.
    u=bool(re.search(r"(?:unidade\s+consumidora|\buc\b|codigo\s+da\s+instalacao|\binstalacao\b)[\s:.-]{0,18}"+uc_pattern(uc),t))
    r=bool(re.search(r"(?:referencia|competencia|mes\s+de\s+referencia|mes\s+ref\.?)[\s:.-]{0,18}"+ref_pattern(target),t))
    return u,r

def validate_pdf(file,uc,target):
    from pypdf import PdfReader
    with file.open("rb") as f:
        if f.read(5)!=b"%PDF-": raise Pending("RESPOSTA_NAO_PDF")
    try:
        reader=PdfReader(str(file))
        if reader.is_encrypted: raise Pending("PDF_PROTEGIDO")
        text="\n".join(p.extract_text() or "" for p in reader.pages)
    except Pending: raise
    except Exception: raise Pending("PDF_ILEGIVEL")
    if not text.strip(): raise Pending("PDF_SEM_TEXTO_OCR_NECESSARIO")
    u,r=text_checks(text,uc,target)
    if not u or not r: raise Pending("PDF_UC_OU_REFERENCIA_NAO_CONFIRMADA")

def key(row,target):
    return hashlib.sha256((str(row.get("id_condominio",""))+"|"+digits(row.get("uc"))+"|"+target).encode()).hexdigest()[:20]

def loc(page,selector):
    if not selector: raise Pending("SELETOR_NAO_CONFIGURADO")
    l=page.locator(selector)
    l.first.wait_for(state="visible")
    if l.count()!=1: raise Pending("SELETOR_AMBIGUO")
    return l

def match_row(page,selector,uc,target,mode):
    if not selector: raise Pending("LINHAS_NAO_CONFIGURADAS")
    rows=page.locator(selector)
    rows.first.wait_for(state="visible")
    found=[]
    for i in range(rows.count()):
        row=rows.nth(i)
        if not row.is_visible(): continue
        text=fold(row.inner_text())
        u=bool(re.search(uc_pattern(uc),text))
        r=bool(re.search(ref_pattern(target),text))
        if (mode=="uc" and u) or (mode=="referencia" and r) or (mode=="ambos" and u and r):
            found.append(row)
    if len(found)!=1: raise Pending("LINHA_NAO_ENCONTRADA_OU_AMBIGUA")
    return found[0]

def guard(page):
    if not route_ok(page.url): raise Pending("DOMINIO_NAO_AUTORIZADO")
    # Não tentar contornar desafios. Não considerar iframes invisíveis como CAPTCHA.
    for selector in ('iframe[title*="challenge" i]', 'iframe[title*="recaptcha" i]', 'iframe[title*="captcha" i]', 'input[name*="captcha" i]'):
        if any(x.is_visible() for x in page.locator(selector).all()):
            raise Pending("VALIDACAO_HUMANA_NECESSARIA")

def ready(flow):
    if not flow.get("url") or not flow.get("passos"): return False
    try: safe_url(flow["url"])
    except Pending: return False
    actions=[x.get("acao") for x in flow["passos"]]
    return actions.count("baixar")+actions.count("baixar_linha")==1 and actions[-1] in ("baixar","baixar_linha") and all(a in ("preencher","clicar","selecionar","linha","baixar","baixar_linha","ir","aguardar") for a in actions)

def execute(browser,flow,row,target,method,credentials,out,timeout):
    if not ready(flow): raise Pending("FLUXO_NAO_CALIBRADO")
    # Contexto novo por tentativa: cookies e sessões não se misturam.
    login_values=credentials() if method=="vinculados" else {}
    context=browser.new_context(accept_downloads=True)
    page=context.new_page()
    page.set_default_timeout(timeout)
    response_meta=[]
    def response(resp):
        try:
            if route_ok(resp.url) and resp.request.method=="POST":
                ct=(resp.headers.get("content-type") or "").split(";")[0].lower()
                if ct=="application/pdf": response_meta.append(True)
        except Exception: pass
    page.on("response",response)
    vals={"documento":digits(row.get("documento")),"cep":digits(row.get("cep")),
          "uc":digits(row["uc"]),"referencia":target, "tipo_documento":"CNPJ" if len(digits(row.get("documento")))==14 else "CPF"}
    vals.update(login_values)
    tmp=out.with_suffix(".part")
    try:
        page.goto(safe_url(flow["url"]),wait_until="domcontentloaded")
        for step in flow["passos"]:
            guard(page)
            a=step["acao"]
            selector=step.get("seletor")
            if a=="ir": page.goto(safe_url(step["url"]),wait_until="domcontentloaded"); continue
            if a=="aguardar": loc(page,selector); continue
            if a in ("linha","baixar_linha"):
                rowloc=match_row(page,step.get("linhas"),vals["uc"],target,step.get("por","ambos"))
                elem=rowloc.locator(selector) if selector else rowloc
                elem.first.wait_for(state="visible")
                if elem.count()!=1: raise Pending("ACAO_LINHA_AMBIGUA")
            else: elem=loc(page,selector)
            guard(page)
            if a=="preencher":
                field=step.get("campo")
                if field not in FIELDS or not vals.get(field): raise Pending("CAMPO_SEM_DADO")
                # Segredos apenas em campos da página HTTPS autorizada; nunca em arquivo.
                elem.fill(vals[field])
            elif a=="selecionar":
                field=step.get("campo")
                if field not in ("tipo_documento","referencia"): raise Pending("CAMPO_SELECT_INVALIDO")
                elem.select_option(label=vals[field])
            elif a in ("clicar","linha"): elem.click()
            elif a in ("baixar","baixar_linha"):
                with page.expect_download(timeout=timeout) as event:
                    elem.click()
                download=event.value
                download.save_as(str(tmp))
                validate_pdf(tmp,vals["uc"],target)
                tmp.replace(out)
                return "PDF_VALIDADO_POST" if response_meta else "PDF_VALIDADO"
            else: raise Pending("ACAO_INVALIDA")
        raise Pending("DOWNLOAD_NAO_EXECUTADO")
    finally:
        if tmp.exists(): tmp.unlink()
        context.close()

PICK_JS = """() => {
 window.__lightPick = null;
 if(window.__lightPickerInstalled) return;
 window.__lightPickerInstalled=true;
 function selector(e) {
   if(e.id && /^[a-zA-Z_][a-zA-Z0-9_:$.-]{0,150}$/.test(e.id)) {
     const s='#'+CSS.escape(e.id); if(document.querySelectorAll(s).length===1) return s;
   }
   const parts=[];
   for(let x=e; x && x.nodeType===1; x=x.parentElement) {
     let n=1; for(let p=x.previousElementSibling;p;p=p.previousElementSibling) if(p.tagName===x.tagName)n++;
     parts.unshift(x.tagName.toLowerCase()+':nth-of-type('+n+')');
   }
   return parts.join(' > ');
 }
 document.addEventListener('click', e=>{
   if(!e.altKey) return;
   e.preventDefault();e.stopImmediatePropagation();
   const el=e.target.closest('input,button,select,a,textarea,[role=button]')||e.target;
   const row=el.closest('tr');
   let rows=null;
   if(row && row.parentElement) rows=selector(row.parentElement)+' > tr';
   let relative=null;
   if(row && el!==row) {
     const parts=[];
     for(let x=el;x && x!==row;x=x.parentElement){
       let n=1; for(let p=x.previousElementSibling;p;p=p.previousElementSibling)if(p.tagName===x.tagName)n++;
       parts.unshift(x.tagName.toLowerCase()+':nth-of-type('+n+')');
     }
     relative=':scope > '+parts.join(' > ');
   }
   window.__lightPick={selector:selector(el),rows,relative};
 },true);
}"""

def choose(page):
    page.evaluate("location.href")
    guard(page)
    page.evaluate(PICK_JS)
    print("Na janela da Light: segure ALT e clique no elemento. Solte ALT depois.",flush=True)
    page.wait_for_function("window.__lightPick !== null",timeout=120000)
    picked=page.evaluate("window.__lightPick")
    if not picked or not picked.get("selector"): raise Pending("SELETOR_NAO_CAPTURADO")
    return picked

def calibrate(args,cfg,path):
    from playwright.sync_api import sync_playwright
    method=args.fluxo
    with sync_playwright() as p:
        browser=p.chromium.launch(channel="msedge",headless=False)
        context=browser.new_context(accept_downloads=True)
        page=context.new_page()
        try:
            initial=cfg[method].get("url") or BASE
            page.goto(safe_url(initial),wait_until="domcontentloaded")
            print("Navegue manualmente até a tela INICIAL desse fluxo, antes de preencher dados.")
            input("Quando pronta, pressione Enter aqui: ")
            url=safe_url(page.evaluate("location.href")); steps=[]
            print("Em cada etapa capture o elemento com ALT+clique e, quando solicitado, execute a ação normalmente na janela para avançar.")
            print("Nenhum valor preenchido, texto da tela, cookie ou corpo HTTP será registrado.")
            while True:
                print("\n1 preencher | 2 clicar | 3 selecionar lista | 4 clicar linha UC/ref | 5 baixar | 6 baixar em linha | 7 ir para URL atual | 8 aguardar elemento | 0 cancelar")
                choice=input("Ação: ").strip()
                if choice=="0": return
                if choice=="7":
                    input("Navegue manualmente à URL estática desejada; Enter: ")
                    steps.append({"acao":"ir","url":safe_url(page.evaluate("location.href"))}); continue
                if choice not in ("1","2","3","4","5","6","8"): continue
                picked=choose(page)
                action={"1":"preencher","2":"clicar","3":"selecionar","4":"linha","5":"baixar","6":"baixar_linha","8":"aguardar"}[choice]
                step={"acao":action,"seletor":picked["selector"]}
                if choice in ("1","3"):
                    print("Campos: documento, cep, uc, referencia, login, senha, tipo_documento")
                    field=input("Qual variável esse campo recebe? ").strip()
                    if field not in FIELDS or (choice=="3" and field not in ("referencia","tipo_documento")):
                        print("Campo inválido."); continue
                    step["campo"]=field
                if choice in ("4","6"):
                    if not picked.get("rows"):
                        print("Escolha um botão/link dentro de uma linha HTML <tr>."); continue
                    mode=input("Localizar por uc, referencia ou ambos? ").strip()
                    if mode not in ("uc","referencia","ambos"): continue
                    step.update(linhas=picked["rows"],seletor=picked["relative"],por=mode)
                steps.append(step)
                if choice in ("5","6"):
                    cfg[method]={"url":url,"passos":steps}
                    backup=path.with_suffix(".bak.json")
                    if path.exists(): backup.write_text(path.read_text(encoding="utf-8"),encoding="utf-8")
                    path.write_text(json.dumps(cfg,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
                    print("Fluxo salvo. Revise apenas seletores técnicos antes do primeiro teste."); return
                input("Execute essa ação normalmente no Edge, se necessário, e pressione Enter: ")
        finally:
            context.close(); browser.close()

def report_append(path,row):
    first=not path.exists()
    with path.open("a",encoding="utf-8-sig" if first else "utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=["id_condominio","chave","referencia","estrategia","status","arquivo"],delimiter=";")
        if first: w.writeheader()
        w.writerow({k: ("'"+v if isinstance(v,str) and v.startswith(("=", "+", "-", "@", "\t", "\r")) else v) for k,v in row.items()})

def run(args,cfg):
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
    with Path(args.csv).open(encoding="utf-8-sig",newline="") as f: rows=list(csv.DictReader(f,delimiter=";"))
    if not rows: print("CSV vazio."); return
    needed={"id_condominio","uc","documento","cep","ultima_ref_paga","referencia_alvo","regra","ja_anexada"}
    if not needed.issubset(rows[0]): raise Pending("COLUNAS_CSV_INCORRETAS")
    out=Path("faturas");out.mkdir(exist_ok=True)
    report=Path("relatorio.csv")
    secret={}
    def creds():
        if not secret:
            secret["login"]=getpass.getpass("Login Light (não será gravado): ")
            secret["senha"]=getpass.getpass("Senha Light (não será gravada): ")
            if not secret["login"] or not secret["senha"]: raise Pending("CREDENCIAIS_AUSENTES")
        return secret
    if not any(ready(cfg[m]) for m in ("publica","vinculados")):
        print("Calibre pelo menos um fluxo antes de executar. Veja README.md."); return
    with sync_playwright() as p:
        browser=p.chromium.launch(channel="msedge",headless=not args.visivel)
        try:
            for row in rows[:args.limite] if args.limite else rows:
                target=""; k=""; method=""; file=None
                status="PENDENTE"
                try:
                    target,methods=plan(row);k=key(row,target)
                    if not methods: status="JA_ANEXADA"
                    elif methods==["sindico"]: status="SOLICITAR_AO_SINDICO"
                    else:
                        file=out/(k+"_"+target.replace("/","-")+".pdf")
                        if file.exists():
                            validate_pdf(file,digits(row["uc"]),target);status="JA_BAIXADA_VALIDADA"
                        else:
                            failures=[]
                            for method in methods:
                                try:
                                    status=execute(browser,cfg[method],row,target,method,creds,file,int(cfg.get("timeout_ms",25000)))
                                    break
                                except Pending as e:
                                    failures.append(method+":"+str(e))
                                    if str(e) in ("VALIDACAO_HUMANA_NECESSARIA","DOMINIO_NAO_AUTORIZADO"): break
                                except PWTimeout: failures.append(method+":TEMPO_ESGOTADO")
                                except Exception: failures.append(method+":ERRO_DE_NAVEGACAO")
                                finally: time.sleep(max(2,float(cfg.get("intervalo_segundos",3))))
                            else: method=",".join(methods)
                            if not file.exists(): status="PENDENTE|"+"|".join(failures)
                except Pending as e: status="PENDENTE|"+str(e)
                print(row.get("id_condominio",""),target,status,flush=True)
                report_append(report,{"id_condominio":row.get("id_condominio",""),"chave":k,"referencia":target,"estrategia":method,"status":status,"arquivo":file.name if file and file.exists() and status in ("PDF_VALIDADO","PDF_VALIDADO_POST","JA_BAIXADA_VALIDADA") else ""})
        finally:
            browser.close();secret.clear()

def tests():
    assert next_ref("12/2025")=="01/2026"
    assert next_ref("11/2026")=="12/2026"
    r={"id_condominio":"A","uc":"123456","documento":"00000000000000","cep":"00000000","ultima_ref_paga":"11/2025","regra":"normal"}
    assert plan(r)==("12/2025",["publica","vinculados"])
    assert plan(dict(r,regra="sindico"))[1]==["sindico"]
    assert plan(dict(r,ja_anexada="sim"))[1]==[]
    assert plan(dict(r,cep=""))[1]==["vinculados"]
    assert text_checks("Unidade consumidora: 123456\nReferência: 12/2025","123456","12/2025")== (True,True)
    assert text_checks("UC 9123456\nReferência: 12/2025","123456","12/2025")== (False,True)
    assert text_checks("UC 123456\nVencimento: 12/2025","123456","12/2025")== (True,False)
    assert text_checks("UC 123456\nReferência: dez/25","123456","12/2025")== (True,True)
    assert not route_ok(BASE+".evil.test/")
    assert not ready({"url":BASE,"passos":[]})
    assert ready({"url":BASE,"passos":[{"acao":"baixar","seletor":"#x"}]})
    print("Autotestes OK: decisão, virada de ano, UC/ref, domínio e calibração.")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",default="configuracao.json")
    sub=parser.add_subparsers(dest="cmd",required=True)
    sub.add_parser("teste")
    c=sub.add_parser("calibrar");c.add_argument("fluxo",choices=["publica","vinculados"])
    r=sub.add_parser("executar");r.add_argument("--csv",required=True);r.add_argument("--limite",type=int,default=1);r.add_argument("--visivel",action="store_true")
    args=parser.parse_args()
    if args.cmd=="teste": tests();return
    path=Path(args.config);cfg=json.loads(path.read_text(encoding="utf-8"))
    if args.cmd=="calibrar": calibrate(args,cfg,path)
    else:
        if args.limite<0: parser.error("--limite deve ser positivo ou 0 para todos")
        run(args,cfg)

if __name__=="__main__":
    try: main()
    except Pending as e: print("Interrompido:",str(e));sys.exit(2)
    except KeyboardInterrupt: print("\nCancelado.");sys.exit(130)
    except ImportError: print("Instale as dependências: py -m pip install -r requisitos.txt");sys.exit(2)
    except Exception: print("Falha de execução/configuração. Confira Edge, CSV e seletores.");sys.exit(2)
