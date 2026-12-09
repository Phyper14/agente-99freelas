#!/usr/bin/env python3
"""Agente 99freelas: busca projetos, avalia pelo seu perfil, escreve rascunhos e avisa no Telegram.

NÃO faz login e NÃO envia propostas: você revisa e envia manualmente.
Só usa a biblioteca padrão do Python.

Variáveis de ambiente (opcionais):
    NN_COOKIE                               cookie de sessão do 99freelas (leitura logada)
    ANTHROPIC_API_KEY                       avaliação e proposta por IA
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID    alertas no Telegram

Uso:
    python3 agente.py                       # uma rodada, gera relatorio.html
    python3 agente.py --loop 30             # repete a cada 30 minutos (Ctrl+C encerra com calma)
    python3 agente.py --sem-ia              # sem chamar a API
    python3 agente.py --sem-alerta          # sem Telegram
    python3 agente.py --config outro.json   # usa outro arquivo de configuração (padrão: config.json)
    python3 agente.py --testar-telegram     # envia uma mensagem de exemplo e sai
    python3 agente.py --arquivo pagina.html # testa com HTML salvo, sem internet e sem gravar histórico
"""
import argparse
import logging
import signal
import sys
import threading
from pathlib import Path

from agente99 import app, config

BASE = Path(__file__).resolve().parent


def main(argv=None, base=BASE):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--paginas", type=int)
    ap.add_argument("--sem-ia", action="store_true")
    ap.add_argument("--ia", choices=sorted(config.PROVEDORES_IA),
                    help="provedor de IA desta execução (sobrepõe o config.json); codex só funciona localmente")
    ap.add_argument("--max-avaliacoes", type=int, metavar="N",
                    help="avalia até N projetos nesta execução (sobrepõe ia.max_avaliacoes e eleva max_propostas)")
    ap.add_argument("--sem-alerta", action="store_true")
    ap.add_argument("--arquivo")
    ap.add_argument("--config", help="caminho do config.json (padrão: config.json ao lado do agente)")
    ap.add_argument("--enviar-relatorio", action="store_true", help="envia o relatório desta rodada ao Telegram")
    ap.add_argument("--testar-telegram", action="store_true", help="envia uma mensagem de exemplo e sai")
    ap.add_argument("--verificar-sessao", action="store_true", help="testa o NN_COOKIE e sai")
    ap.add_argument("--loop", type=int, metavar="MIN")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.testar_telegram:  # não depende do perfil: roda mesmo sem config.json
        return app.testar_telegram()
    try:
        cfg = config.carregar(args.config or base / "config.json")
    except config.ConfigError as e:
        logging.error("config inválida: %s", e)
        return 2

    if args.ia:
        cfg["ia"] = {**cfg["ia"], "provedor": args.ia}  # cópia: cfg["ia"] pode ser o dicionário de padrões
    if args.max_avaliacoes:
        if args.max_avaliacoes < 1:
            logging.error("--max-avaliacoes deve ser >= 1")
            return 2
        # max_propostas define quantos candidatos chegam à IA: sem elevá-lo, o limite novo não teria efeito.
        cfg = {**cfg, "ia": {**cfg["ia"], "max_avaliacoes": args.max_avaliacoes},
               "max_propostas": max(cfg["max_propostas"], args.max_avaliacoes)}
    parar = threading.Event()
    if args.verificar_sessao:
        return app.verificar_sessao(cfg, parar)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: parar.set())

    while not parar.is_set():
        try:
            app.rodar(cfg, args, base, parar)
        except Exception:  # uma rodada ruim não derruba o modo --loop
            logging.exception("rodada falhou")
            if not args.loop:
                return 1
        if not args.loop:
            break
        parar.wait(args.loop * 60)
    logging.info("encerrado")
    return 0


if __name__ == "__main__":
    sys.exit(main())
