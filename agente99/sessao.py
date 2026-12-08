"""Sessão logada opcional: o cookie vem de NN_COOKIE (variável de ambiente) e nunca é logado."""
import os
import re
import urllib.parse
from pathlib import Path

from .parser import Arvore, texto_de

HOST = "www.99freelas.com.br"
ARQUIVO_COOKIE = Path(__file__).resolve().parent.parent / ".nn_cookie"


def _ler_arquivo():
    try:
        return ARQUIVO_COOKIE.read_text(encoding="utf-8")
    except OSError:
        return ""


def cookie():
    """Cookie válido ou None: NN_COOKIE tem prioridade; senão o arquivo .nn_cookie (gerado por
    scripts/capturar_cookie.py). Rejeita quebra de linha (injeção de cabeçalho)."""
    valor = (os.environ.get("NN_COOKIE") or _ler_arquivo()).strip()
    if not valor or re.search(r"[\r\n]", valor):
        return None
    return valor


def cabecalho_para(url):
    """Só anexa o cookie a requisições para o próprio 99freelas, mesmo que a config mude a URL."""
    c = cookie()
    if c and urllib.parse.urlsplit(url).hostname == HOST:
        return {"Cookie": c}
    return {}


def logado(html_texto):
    """A página marca o usuário em `var tipoUsuario = parseInt('N')`; 2 = freelancer."""
    m = re.search(r"var tipoUsuario = parseInt\('(\d*)'\)", html_texto)
    return bool(m and m.group(1) == "2")


def _achar_por_classe(no, classe, saida):
    for f in no.filhos:
        if isinstance(f, str):
            continue
        if classe in f.attrs.get("class", "").split():
            saida.append(f)
        _achar_por_classe(f, classe, saida)


def filtros_de_freelancer(html_texto):
    """Rótulos dos 'outros filtros' que só aparecem logado (para você ver o que existe)."""
    arv = Arvore()
    arv.feed(html_texto)
    achados = []
    _achar_por_classe(arv.raiz, "outros-filtros-list-container", achados)
    return [texto_de(n) for n in achados if texto_de(n)]
