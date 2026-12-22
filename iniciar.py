from pathlib import Path
import subprocess
import sys
from threading import Thread
from time import sleep
import webbrowser

if __name__ == "__main__":
    raiz = Path(__file__).resolve().parent
    python_local = raiz / ".venv" / "Scripts" / "python.exe"
    if python_local.is_file() and Path(sys.executable) != python_local:
        raise SystemExit(subprocess.call([str(python_local), str(raiz / "iniciar.py")], cwd=raiz))

import httpx
import uvicorn

from sinai.app import criar, ORIGEM, PORTA


def em_execucao():
    try:
        r = httpx.get(ORIGEM + "/api/sincronizar", timeout=1, trust_env=False)
        return r.is_success and "ativo" in r.json()
    except (httpx.HTTPError, ValueError):
        return False


def abrir():
    for _ in range(40):
        if em_execucao():
            webbrowser.open(ORIGEM)
            return
        sleep(0.25)


if __name__ == "__main__":
    if em_execucao():
        webbrowser.open(ORIGEM)
        raise SystemExit(0)
    app = criar()
    print(f"Sinai Connect em {ORIGEM} - mantenha esta janela aberta enquanto usar o painel.")
    Thread(target=abrir, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=PORTA, access_log=False, proxy_headers=False)
