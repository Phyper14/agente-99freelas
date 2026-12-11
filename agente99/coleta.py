"""Download educado da listagem: pausa entre páginas, backoff e parada em bloqueio."""
import itertools
import logging
import urllib.error
import urllib.parse
import urllib.request

from . import sessao
from .parser import extrair_mercado, extrair_projetos

log = logging.getLogger("agente99.coleta")
UA = "Mozilla/5.0 (compatible; agente-pessoal-99freelas/2.0)"


class Bloqueado(Exception):
    """O site pediu para parar (403/429). Não insistimos."""


def baixar(url, parar, tentativas=3, timeout=30):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9", **sessao.cabecalho_para(url)})
    for i in range(tentativas):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code in (403, 429):
                raise Bloqueado(f"HTTP {e.code} em {url}") from None
            if e.code < 500 or i == tentativas - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if i == tentativas - 1:
                raise
        if parar.wait(3 * (i + 1)):
            raise InterruptedError
    raise RuntimeError("inalcançável")


def ler_mercado(pr, parar):
    """Média de valor e prazo das propostas do projeto (página /project/bid/, só logado).
    None se a página não trouxer o bloco (cookie ausente ou expirado). Bloqueado sobe: quem chama para."""
    return extrair_mercado(baixar(pr["url"].replace("/project/", "/project/bid/", 1), parar))


def coletar(cfg, paginas, parar, eventos=None):
    """Devolve {id: projeto}. Uma busca que falha é registrada e pulada, as outras seguem."""
    todos = {}
    extra = urllib.parse.urlencode(cfg.get("filtros_logado") or {}) if sessao.cookie() else ""
    checou_sessao = not sessao.cookie()
    feitas, teto = 0, cfg["max_requisicoes"]
    modelos = [cfg["url_listagem"], *cfg.get("listagens_extras", [])]
    for modelo, termo in itertools.product(modelos, cfg.get("palavras_busca") or [""]):
        for p in range(1, paginas + 1):
            if parar.is_set():
                return todos
            if feitas >= teto:
                log.warning("teto de %d requisições por rodada atingido; as buscas restantes ficam para a próxima", teto)
                return todos
            feitas += 1
            url = modelo.format(termo=urllib.parse.quote(termo), pagina=p)
            if extra:
                url += "&" + extra
            try:
                pagina = baixar(url, parar)
                if not checou_sessao:
                    checou_sessao = True
                    if not sessao.logado(pagina):
                        log.error("NN_COOKIE definido, mas o site respondeu como visitante: cookie "
                                  "inválido ou expirado. Seguindo sem login.")
                        if eventos is not None:
                            eventos.append("cookie_expirado")
                novos = extrair_projetos(pagina)
            except Bloqueado as e:
                log.error("bloqueado pelo site, encerrando coleta: %s", e)
                return todos
            except InterruptedError:
                return todos
            except (urllib.error.URLError, TimeoutError) as e:
                log.warning("falhou %s: %s", url, e)
                break
            if not novos:
                break
            for pr in novos:
                todos.setdefault(pr["id"], pr)
            parar.wait(cfg["pausa_segundos"])
    return todos


def _url_do_filtro(url, parametro):
    """Monta a URL como o próprio site: sem parâmetros vazios e sem page=1."""
    partes = urllib.parse.urlsplit(url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(partes.query, keep_blank_values=True)
             if v and not (k == "page" and v == "1")]
    query.append((parametro, "true"))
    return urllib.parse.urlunsplit(partes._replace(query=urllib.parse.urlencode(query)))


def ids_com_filtro(cfg, parametro, parar, max_paginas=5):
    """IDs que o site lista para um filtro de freelancer (ex.: 'projetos-com-proposta-enviada').
    Os filtros do site são de inclusão, então usamos a lista para excluir localmente."""
    ids = set()
    for p in range(1, max_paginas + 1):
        if parar.is_set():
            break
        url = _url_do_filtro(cfg["url_listagem"].format(termo="", pagina=p), parametro)
        try:
            achados = extrair_projetos(baixar(url, parar))
        except (Bloqueado, InterruptedError, urllib.error.URLError, TimeoutError) as e:
            log.warning("não consegui listar %s: %s", parametro, e)
            break
        if not achados:
            break
        ids |= {a["id"] for a in achados}
        parar.wait(cfg["pausa_segundos"])
    return ids
