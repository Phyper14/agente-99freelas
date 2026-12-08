#!/usr/bin/env python3
"""Captura o cookie de sessão do 99freelas abrindo um navegador onde VOCÊ faz o login.

A senha nunca passa por este script: você digita no site. O perfil do navegador fica fora do
repositório (~/.cache/agente99), então nas próximas vezes o login costuma já estar salvo.

Dependência opcional (não é usada pelo agente em si):
    python3 -m venv .venv-cookie && .venv-cookie/bin/pip install -r scripts/requirements-cookie.txt
    .venv-cookie/bin/playwright install chromium

Uso:
    .venv-cookie/bin/python scripts/capturar_cookie.py                       # grava .nn_cookie (0600)
    .venv-cookie/bin/python scripts/capturar_cookie.py --github-secret       # também atualiza o secret NN_COOKIE
    .venv-cookie/bin/python scripts/capturar_cookie.py --github-secret --repo dono/repo
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
from agente99 import sessao  # noqa: E402

URL = "https://www.99freelas.com.br/projects"
PERFIL = Path.home() / ".cache" / "agente99" / "perfil"


def montar_cabecalho(cookies):
    """Cookies do Playwright -> valor do cabeçalho Cookie, só os do 99freelas."""
    def do_site(dominio):
        d = dominio.lstrip(".")
        return d == "99freelas.com.br" or d.endswith(".99freelas.com.br")

    return "; ".join(f"{c['name']}={c['value']}" for c in cookies if do_site(c.get("domain", "")))


def salvar(caminho, valor):
    """Grava com permissão 0600 desde a criação (sem janela em que outro usuário leria)."""
    fd = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(valor)
    os.chmod(caminho, 0o600)


def atualizar_secret(valor, repo):
    """O valor vai pela entrada padrão do gh, nunca pela linha de comando."""
    cmd = ["gh", "secret", "set", "NN_COOKIE"] + (["--repo", repo] if repo else [])
    subprocess.run(cmd, input=valor, text=True, check=True)


def capturar(timeout):
    from playwright.sync_api import sync_playwright  # import tardio: dependência opcional
    PERFIL.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(PERFIL), headless=False)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(URL)
            print("Faça login na janela do navegador (se ainda não estiver logado)...", file=sys.stderr)
            limite = time.time() + timeout
            while time.time() < limite:
                time.sleep(3)
                try:
                    if sessao.logado(page.content()):
                        return montar_cabecalho(ctx.cookies(URL))
                    if "/projects" not in page.url:
                        continue  # está no login; espera
                    page.reload()
                except Exception:  # navegação em andamento durante o login
                    continue
            return None
        finally:
            ctx.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--timeout", type=int, default=300, help="segundos esperando o login (padrão 300)")
    ap.add_argument("--github-secret", action="store_true", help="atualiza o secret NN_COOKIE via gh")
    ap.add_argument("--repo", help="dono/repo do secret (padrão: o repositório do diretório atual)")
    args = ap.parse_args()

    valor = capturar(args.timeout)
    if not valor:
        print("Não consegui confirmar o login a tempo; nada foi gravado.", file=sys.stderr)
        return 1
    salvar(sessao.ARQUIVO_COOKIE, valor)
    print(f"Cookie salvo em {sessao.ARQUIVO_COOKIE} (0600). O agente o lê sozinho.", file=sys.stderr)
    if args.github_secret:
        atualizar_secret(valor, args.repo)
        print("Secret NN_COOKIE atualizado no GitHub.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
