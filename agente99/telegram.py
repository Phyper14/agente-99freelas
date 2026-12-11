"""Alerta por Telegram. Token e chat_id só por variável de ambiente; nunca logamos a URL (tem o token)."""
import html
import json
import logging
import os
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from . import relatorio

log = logging.getLogger("agente99.telegram")
LIMITE = 4000  # a API aceita 4096; margem para as tags


def configurado():
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def montar_mensagem(pr):
    e = html.escape
    ia = pr.get("avaliacao")
    nota = f"IA {relatorio.nota_texto(ia)}" if ia else f"{pr['pontos']} pts"
    linhas = [f"<b>{e(pr['titulo'])}</b>", f"{nota} · orçamento sugerido R$ {pr['orcamento']:.0f}"]
    if ia and ia["prazo_dias"]:
        linhas[-1] += f" · {ia['prazo_dias']} dias"
    if pr["meta"]["propostas"] is not None:
        linhas.append(f"{pr['meta']['propostas']} propostas até agora")
    if pr.get("mercado"):
        linhas.append(f"média dos concorrentes: R$ {pr['mercado']['valor']:.0f} em {pr['mercado']['dias']} dias")
    if ia and ia["resumo"]:
        linhas.append(e(ia["resumo"]))
    if pr.get("escopo_curto"):
        linhas.append("★ Escopo curto: bom para a primeira avaliação")
    if ia and ia["riscos"]:
        linhas.append("⚠ " + e("; ".join(ia["riscos"])))
    linhas.append(e(pr["url"]))
    cabeca = "\n".join(linhas)
    espaco = LIMITE - len(cabeca) - len("\n\n<pre></pre>") - 20
    proposta = e(pr["proposta"])
    if len(proposta) > espaco:
        proposta = proposta[:max(espaco, 0)] + "…"
    return f"{cabeca}\n\n<pre>{proposta}</pre>"


def _post(metodo, corpo, tipo, rotulo, timeout):
    """Uma chamada à API do Telegram. A URL carrega o token: nunca vai para o log."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{metodo}", data=corpo,
                                 headers={"content-type": tipo})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r).get("ok") is True
    except urllib.error.HTTPError as e:
        log.error("Telegram recusou %s: HTTP %s", rotulo, e.code)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        log.error("Telegram indisponível para %s (%s)", rotulo, type(e).__name__)
    return False


def _enviar_texto(texto, rotulo, timeout=20):
    if not configurado():
        return False
    corpo = json.dumps({"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": texto, "parse_mode": "HTML",
                        "disable_web_page_preview": True}).encode()
    return _post("sendMessage", corpo, "application/json", rotulo, timeout)


def enviar_arquivo(caminho, legenda, timeout=30):
    """Envia um arquivo ao seu chat (multipart). True se o Telegram aceitou."""
    if not configurado():
        return False
    limite = uuid.uuid4().hex

    def campo(nome, valor):
        return f'--{limite}\r\nContent-Disposition: form-data; name="{nome}"\r\n\r\n{valor}\r\n'.encode()

    cabeca = (f'--{limite}\r\nContent-Disposition: form-data; name="document"; '
              f'filename="{Path(caminho).name}"\r\nContent-Type: text/html\r\n\r\n').encode()
    corpo = (campo("chat_id", os.environ["TELEGRAM_CHAT_ID"]) + campo("caption", legenda) + cabeca
             + Path(caminho).read_bytes() + f"\r\n--{limite}--\r\n".encode())
    return _post("sendDocument", corpo, f"multipart/form-data; boundary={limite}", "o relatório", timeout)


def enviar(pr, timeout=20):
    """True se o Telegram aceitou o alerta do projeto."""
    return _enviar_texto(montar_mensagem(pr), f"o projeto {pr['id']}", timeout)


def avisar(texto):
    """Aviso operacional (ex.: cookie expirado). Texto fixo do agente, sem conteúdo de terceiros."""
    return _enviar_texto(html.escape(texto), "o aviso", 20)
