"""Observa a navegação manual na Light sem ler valores de formulários."""
from datetime import datetime
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlparse

from .portal import HOST, URLS, abrir_edge

CONTROLES = ("Entrar", "Clientes vinculados", "Para empresa", "Pesquisar",
             "Acessar cliente", "Voltar", "Prosseguir", "Baixar")

OBSERVAR = r"""
document.addEventListener("click", (evento) => {
    if (!evento.isTrusted) return;
    const caminho = evento.composedPath().filter(e => e instanceof Element);
    const acionavel = caminho.find(e => e.matches('a,button,input[type="submit"],[role="button"],[role="tab"]'));
    if (!acionavel) return;
    const rotulo = (acionavel.getAttribute("aria-label") || acionavel.innerText ||
        (acionavel.type === "submit" ? acionavel.value : "")).trim();
    window.sinaiMapearControle({
        rotulo,
        tag: acionavel.tagName,
        ids: caminho.slice(0, caminho.indexOf(acionavel) + 4).map(e => e.id).filter(Boolean)
    }).catch(() => {});
}, true);
"""


def caminho_publico(url):
    p = urlparse(url)
    if p.scheme == "https" and p.netloc == HOST:
        return p.path if re.fullmatch(r"/[A-Za-z_/]+\.aspx", p.path, re.I) else "/"
    return None


def controle_seguro(evento):
    bruto = str(evento.get("rotulo", "")).strip().casefold()
    if bruto.startswith("arrow_back"):
        bruto = bruto.removeprefix("arrow_back").strip()
    ids = []
    for valor in evento.get("ids", [])[:6]:
        if isinstance(valor, str) and re.fullmatch(r"(?:AGV_|OutSystemsUIWeb_|RichWidgets_)[A-Za-z0-9_]{1,240}", valor):
            if not re.search(r"\d{5}", valor):
                ids.append("_".join(valor.split("_")[-5:]))
    tag = evento.get("tag")
    return {
        "controle": next((r for r in CONTROLES if r.casefold() == bruto), "Outro controle"),
        "tag": tag if tag in ("A", "BUTTON", "INPUT", "DIV", "SPAN") else "Outro",
        "ids": ids,
    }


def executar():
    from playwright.sync_api import Error

    dados = Path(__file__).resolve().parent.parent / "dados"
    dados.mkdir(parents=True, exist_ok=True)
    log = dados / f"mapa-light-{datetime.now():%Y%m%d-%H%M%S}.log"

    def gravar(evento, **campos):
        registro = json.dumps({"hora": datetime.now().isoformat(timespec="seconds"), "evento": evento, **campos},
                              ensure_ascii=False)
        with log.open("a", encoding="utf-8") as arquivo:
            arquivo.write(registro + "\n")
        print(registro, flush=True)

    with TemporaryDirectory(prefix="mapear-light-", dir=dados, ignore_cleanup_errors=True) as perfil:
        with abrir_edge(Path(perfil)) as sessao:
            def registrar_clique(origem, evento):
                caminho = caminho_publico(origem["frame"].url)
                if caminho and isinstance(evento, dict):
                    gravar("clique", pagina=caminho, quadro=origem["frame"].parent_frame is not None,
                           **controle_seguro(evento))

            def observar(pagina):
                def navegou(frame):
                    caminho = caminho_publico(frame.url)
                    if caminho:
                        gravar("navegacao", pagina=caminho, quadro=frame.parent_frame is not None)
                pagina.on("framenavigated", navegou)

            sessao.expose_binding("sinaiMapearControle", registrar_clique)
            sessao.add_init_script(OBSERVAR)
            sessao.on("page", observar)
            pagina = sessao.pages[0]
            observar(pagina)
            pagina.goto(URLS["login"], wait_until="commit", timeout=60000)
            gravar("diagnostico_aberto")
            limite = monotonic() + 300
            while sessao.pages and monotonic() < limite:
                try:
                    sessao.pages[0].wait_for_timeout(350)
                except Error:
                    if not sessao.pages:
                        break
                    raise
            gravar("diagnostico_encerrado")


if __name__ == "__main__":
    executar()
