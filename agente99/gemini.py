"""Chamada ao Gemini (generateContent). No plano gratuito o limite é de 15 req/min por modelo,
então espaçamos as chamadas e paramos a rodada quando a cota diária acaba."""
import json
import logging
import os
import time
import urllib.error
import urllib.request

log = logging.getLogger("agente99.gemini")
URL = "https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
INTERVALO_S = 4.5  # 60 s / 15 req = 4 s, com folga
ESPERA_429_S = 20
ESPERA_5XX_S = 10
ERROS_TEMPORARIOS = (500, 502, 503, 504)  # sobrecarga do serviço: costuma passar em segundos
TENTATIVAS = 3
_estado = {"ultima": 0.0, "esgotado": False}
_dormir = time.sleep


def limpar():
    _estado.update(ultima=0.0, esgotado=False)


def _extrair(dados):
    try:
        partes = dados["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError):
        bloqueio = (dados.get("promptFeedback") or {}).get("blockReason", "nenhum") if isinstance(dados, dict) else "?"
        log.warning("Gemini sem resposta (bloqueio: %s)", bloqueio)
        return None
    return "".join(p.get("text", "") for p in partes if not p.get("thought"))


def texto(prompt, modelo, timeout=60):
    """Texto da resposta, ou None. A chave vai no cabeçalho (nunca na URL) e nunca é logada."""
    chave = os.environ.get("GEMINI_API_KEY", "").strip()
    if not chave or _estado["esgotado"]:
        return None
    corpo = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 2048,
                             "temperature": 0.4},
    }).encode()
    for tentativa in range(TENTATIVAS):
        espera = INTERVALO_S - (time.monotonic() - _estado["ultima"])
        if espera > 0:
            _dormir(espera)
        _estado["ultima"] = time.monotonic()
        req = urllib.request.Request(URL.format(modelo=modelo), data=corpo, headers={
            "x-goog-api-key": chave, "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return _extrair(json.load(r))
        except urllib.error.HTTPError as e:
            if e.code == 429 and tentativa < TENTATIVAS - 1:
                log.warning("Gemini 429 (limite por minuto?); aguardando %ss", ESPERA_429_S)
                _dormir(ESPERA_429_S)
                continue
            if e.code in ERROS_TEMPORARIOS and tentativa < TENTATIVAS - 1:
                log.warning("Gemini HTTP %s (instável); nova tentativa em %ss", e.code, ESPERA_5XX_S * (tentativa + 1))
                _dormir(ESPERA_5XX_S * (tentativa + 1))
                continue
            if e.code == 429:
                _estado["esgotado"] = True
                log.error("cota do Gemini esgotada; seguindo sem IA até o fim da rodada")
            else:
                log.warning("Gemini falhou: HTTP %s", e.code)
            return None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            log.warning("Gemini falhou (%s)", type(e).__name__)
            return None
    return None
