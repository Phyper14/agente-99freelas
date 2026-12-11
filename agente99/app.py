"""Orquestra uma rodada: coleta -> filtra -> avalia -> relatório -> alerta."""
import logging
import os
import time
import urllib.error
from pathlib import Path

from . import banco, coleta, ia, relatorio, sessao, telegram
from .coleta import Bloqueado, baixar, coletar, ids_com_filtro
from .parser import extrair_projetos
from .pontuacao import (aplicar_concorrencia, escopo_curto, limitar_ao_mercado, limites_do_mercado, pontuar,
                        sugerir_orcamento)

log = logging.getLogger("agente99")


def _avaliar(pr, cfg, usar_ia):
    perfil = cfg["perfil"]
    pr["orcamento"] = sugerir_orcamento(pr, perfil)
    pr["avaliacao"] = (ia.avaliar(pr, perfil, cfg["ia"]["modelo"], provedor=cfg["ia"]["provedor"],
                                  modelo_codex=cfg["ia"].get("modelo_codex", ""))
                       if usar_ia else None)
    av = pr["avaliacao"]
    # A IA devia avaliar e não avaliou (503, cota...): sem nota não há alerta confiável, e o projeto
    # precisa voltar na próxima rodada em vez de ser dado como visto.
    pr["ia_falhou"] = bool(usar_ia and not av)
    if av:
        aplicar_concorrencia(av, pr["meta"]["propostas"], cfg["concorrencia"]["valor_alto"])
        limitar_ao_mercado(av, pr.get("mercado"))
        if av["valor"] and av["valor"] >= perfil.get("minimo", 30):
            pr["orcamento"] = round(av["valor"], -1) or av["valor"]
        pr["proposta"] = av["proposta"]
        pr["escopo_curto"] = escopo_curto(av, cfg["escopo_curto"])
    else:
        pr["proposta"] = relatorio.proposta_modelo(pr, perfil, pr["orcamento"])


def _chave_de_ordem(pr):
    """Nota da IA já descontada a concorrência; sem IA, a pontuação por palavras-chave decide."""
    return (pr["avaliacao"]["nota_final"] if pr["avaliacao"] else -1, pr["pontos"])


def resumo_das_notas(projetos):
    """'6×1, 5×3, 0×2': só contagens, seguro para o log público. Vazio se a IA não avaliou nada."""
    contagem = {}
    for p in projetos:
        if p["avaliacao"]:
            nota = p["avaliacao"]["nota_final"]
            contagem[nota] = contagem.get(nota, 0) + 1
    return ", ".join(f"{n}×{c}" for n, c in sorted(contagem.items(), reverse=True))


def situacao_do_alerta(pr, cfg, agora, enviados):
    """Frase curta para o relatório: por que este projeto alertou ou não."""
    a = cfg["alerta"]
    idade, partes = pr.get("publicado_em"), []
    if idade is not None:
        partes.append(f"publicado há {int((agora - idade) / 3600)} h")
    if pr["id"] in enviados:
        partes.append("alerta enviado")
    elif pr.get("ia_falhou"):
        partes.append("sem alerta: IA indisponível, será reavaliado na próxima rodada")
    elif idade is not None and agora - idade > a["idade_max_horas"] * 3600:
        partes.append(f"sem alerta: mais de {a['idade_max_horas']} h")
    elif pr["avaliacao"] and pr["avaliacao"]["nota_final"] < a["nota_ia_minima"]:
        partes.append(f"sem alerta: nota {pr['avaliacao']['nota_final']} < {a['nota_ia_minima']}")
    elif not pr["avaliacao"] and pr["pontos"] < a["pontos_minimos"]:
        partes.append(f"sem alerta: {pr['pontos']} pts < {a['pontos_minimos']}")
    else:
        partes.append("sem alerta: não enviado (alertas desligados, Telegram ou limite por rodada)")
    return " · ".join(partes)


def merece_alerta(pr, cfg, agora):
    a = cfg["alerta"]
    if pr.get("ia_falhou"):
        return False
    idade = pr.get("publicado_em")
    if idade is not None and agora - idade > a["idade_max_horas"] * 3600:
        return False
    if pr["avaliacao"]:
        return pr["avaliacao"]["nota_final"] >= a["nota_ia_minima"]
    return pr["pontos"] >= a["pontos_minimos"]


def _recente(pr, cfg, agora):
    """Ainda pode alertar: dentro da idade máxima (ou de idade desconhecida)."""
    idade = pr.get("publicado_em")
    return idade is None or agora - idade <= cfg["alerta"]["idade_max_horas"] * 3600


def _sem_exclusivos(novos, cfg):
    """Sem plano premium não dá para propor num projeto exclusivo: ele espera, sem IA e sem ser marcado."""
    if cfg["alerta"]["conta_premium"]:
        return novos
    presos = [p for p in novos if p.get("exclusivo_s")]
    for p in presos:
        if p["pontos"] >= cfg["nota_minima"]:
            # sem título: no CI público o log é aberto a qualquer um (ver LogsPublicos)
            log.info("[%3d pts] exclusivo premium %s, abre em %dh%02dm",
                     p["pontos"], p["id"], p["exclusivo_s"] // 3600, p["exclusivo_s"] % 3600 // 60)
    if presos:
        log.info("%d projetos exclusivos de premium ficam de fora até abrir", len(presos))
    return [p for p in novos if not p.get("exclusivo_s")]


def _ler_mercado(pr, cfg, parar):
    """Guarda em pr["mercado"] a média das propostas (None se não deu para ler). False = o site pediu para parar."""
    pr["mercado"] = None
    try:
        media = coleta.ler_mercado(pr, parar)
    except Bloqueado as e:
        log.error("bloqueado pelo site, sem a média das propostas no resto da rodada: %s", e)
        return False
    except (urllib.error.URLError, TimeoutError, InterruptedError) as e:
        log.warning("média das propostas indisponível em %s: %s", pr["id"], type(e).__name__)
        return True
    if media:
        pr["mercado"] = limites_do_mercado(media, cfg["mercado"]["teto"], cfg["perfil"].get("minimo", 30))
    parar.wait(cfg["pausa_segundos"])
    return True


def rodar(cfg, args, base, parar):
    log.info("coletando projetos...")
    eventos = []
    if args.arquivo:
        projetos = {p["id"]: p for p in extrair_projetos(Path(args.arquivo).read_text(encoding="utf-8"))}
    else:
        projetos = coletar(cfg, args.paginas or cfg["paginas"], parar, eventos)
    log.info("%d projetos lidos", len(projetos))

    db = banco.abrir(base / "vistos.db")
    try:
        _avisar_cookie(db, cfg, args, eventos)
        ignorar = _ids_a_ignorar(cfg, args, parar)
        novos = [p for p in projetos.values() if not banco.ja_visto(db, p["id"])]
        novos = [p for p in novos if p["id"] not in ignorar]
        log.info("%d novos", len(novos))
        for p in novos:
            pontuar(p, cfg["perfil"])
        novos = _sem_exclusivos(novos, cfg)
        # Os recentes vêm primeiro: os antigos não podem mais alertar e, sem essa ordem, ocupavam
        # todas as vagas da IA com os mesmos projetos de maior pontuação.
        inicio = time.time()
        candidatos = sorted((p for p in novos if p["pontos"] >= cfg["nota_minima"]),
                            key=lambda p: (_recente(p, cfg, inicio), p["pontos"]), reverse=True)
        bons = candidatos[: cfg["max_propostas"]]
        # Recente que ficou fora do corte não é marcado como visto: volta na próxima rodada.
        adiados = {p["id"] for p in candidatos[cfg["max_propostas"]:] if _recente(p, cfg, inicio)}
        if adiados:
            log.info("%d projetos recentes ficam para a próxima rodada (limite de %d candidatos)",
                     len(adiados), cfg["max_propostas"])

        usar_ia = cfg["ia"]["ativa"] and not args.sem_ia
        limite_ia = cfg["ia"]["max_avaliacoes"]
        ler_mercado = cfg["mercado"]["ativo"] and not args.arquivo and sessao.cookie() is not None
        for i, p in enumerate(bons):
            com_ia = usar_ia and i < limite_ia
            if com_ia and ler_mercado:
                ler_mercado = _ler_mercado(p, cfg, parar)
            _avaliar(p, cfg, com_ia)
        # A nota da IA reordena: ela enxerga escopo e risco, que palavra-chave não vê.
        bons.sort(key=_chave_de_ordem, reverse=True)

        enviados = _alertar(bons, cfg, args)
        agora = time.time()
        for p in bons:
            p["situacao"] = situacao_do_alerta(p, cfg, agora, enviados)
            p["alertado"] = p["id"] in enviados
        if bons:
            relatorio.gerar(bons, base / "relatorio.html", agora)
        if not args.arquivo:
            banco.guardar_para_resumo(db, bons, agora)
            _enviar_resumo(db, cfg, args, base, agora)
        if bons:
            _enviar_sem_nota(db, cfg, args, [p for p in bons if p.get("ia_falhou")], base / "sem-nota.md")
        if not args.arquivo:
            for p in novos:
                if p.get("ia_falhou") or p["id"] in adiados:
                    continue  # volta na próxima rodada (IA indisponível ou fora do corte)
                banco.marcar(db, p, notificado=p["id"] in enviados)
    finally:
        db.close()
    destino = f" -> {base / 'relatorio.html'}" if bons else " (relatório anterior mantido)"
    log.info("%d bons candidatos, %d alertas%s", len(bons), len(enviados), destino)
    notas = resumo_das_notas(bons)
    if notas:
        log.info("notas finais da IA: %s", notas)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        return  # logs de repositório público: nada sobre o que interessa a você
    for p in bons[:5]:
        log.info("[%3d pts] %s (R$ %.0f)", p["pontos"], p["titulo"][:70], p["orcamento"])


AVISO_COOKIE = ("O cookie do 99freelas (NN_COOKIE) expirou: o agente está lendo como visitante. "
                "Gere outro com scripts/capturar_cookie.py.")


def _avisar_cookie(db, cfg, args, eventos):
    """Um aviso por dia, para não encher o Telegram a cada rodada."""
    if "cookie_expirado" not in eventos or args.sem_alerta or not cfg["alerta"]["ativo"]:
        return
    if telegram.configurado() and banco.pode_avisar(db, "cookie_expirado", 24 * 3600):
        telegram.avisar(AVISO_COOKIE)


def _enviar_resumo(db, cfg, args, base, agora):
    """Resumo de tudo que a IA avaliou nas últimas `relatorio_horas` h, só ao seu Telegram (o repositório é público)."""
    if args.arquivo or args.sem_alerta or not cfg["alerta"]["ativo"] or not telegram.configurado():
        return
    pedido = args.enviar_relatorio is True
    janela = cfg["alerta"]["relatorio_horas"] * 3600
    if not (pedido or cfg["alerta"]["relatorio_diario"]):
        return
    itens = banco.itens_do_resumo(db, agora - janela)
    if not itens:
        return  # nada novo na janela: não gasta o aviso, e a próxima rodada com candidato envia
    if not (pedido or banco.pode_avisar(db, "relatorio_diario", janela, agora)):
        return
    itens.sort(key=_chave_de_ordem, reverse=True)
    relatorio.gerar(itens, base / "resumo.html", agora)
    if telegram.enviar_arquivo(base / "resumo.html", f"Resumo das últimas {cfg['alerta']['relatorio_horas']} h: {len(itens)} projeto(s)"):
        log.info("resumo enviado ao Telegram (%d projetos)", len(itens))


def _enviar_sem_nota(db, cfg, args, falhos, caminho):
    """Os projetos que a IA não avaliou vão, com o texto completo, ao seu Telegram: no máximo a cada 6 h."""
    if not falhos or args.arquivo or args.sem_alerta or not cfg["alerta"]["ativo"] or not telegram.configurado():
        return
    if not (args.enviar_relatorio is True or banco.pode_avisar(db, "sem_nota", 6 * 3600)):
        return
    caminho.write_text(relatorio.sem_nota_md(falhos, cfg["perfil"]), encoding="utf-8")
    if telegram.enviar_arquivo(caminho, f"{len(falhos)} projeto(s) sem nota da IA: cole o arquivo numa conversa para avaliar"):
        log.info("projetos sem nota enviados ao Telegram (%d)", len(falhos))


def _ids_a_ignorar(cfg, args, parar):
    """Com sessão, ignora projetos em que você já propôs (e, se pedir, os já visualizados)."""
    if args.arquivo or not sessao.cookie():
        return set()
    ids = set()
    for chave, parametro in (("ignorar_com_proposta", "projetos-com-proposta-enviada"),
                             ("ignorar_visualizados", "projetos-visualizados")):
        if cfg[chave]:
            achados = ids_com_filtro(cfg, parametro, parar)
            log.info("%d projetos ignorados por %s", len(achados), parametro)
            ids |= achados
    return ids


def _alertar(bons, cfg, args):
    if not cfg["alerta"]["ativo"] or args.arquivo or args.sem_alerta:
        return set()
    if not telegram.configurado():
        if any(merece_alerta(p, cfg, time.time()) for p in bons):
            log.warning("há projetos para alertar, mas TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID não estão definidos")
        return set()
    agora, enviados = time.time(), set()
    for p in bons:
        if len(enviados) >= cfg["alerta"]["max_por_rodada"]:
            break
        if merece_alerta(p, cfg, agora) and telegram.enviar(p):
            enviados.add(p["id"])
    return enviados


def verificar_sessao(cfg, parar):
    """Uma única requisição para saber se o cookie funciona. Código de saída: 0 ok, 1 falhou."""
    if not sessao.cookie():
        log.error("NN_COOKIE não definido (ou inválido)")
        return 1
    url = cfg["url_listagem"].format(termo="", pagina=1)
    pagina = baixar(url, parar)
    if not sessao.logado(pagina):
        log.error("o site respondeu como visitante: cookie inválido ou expirado")
        return 1
    log.info("logado como freelancer")
    for rotulo in sessao.filtros_de_freelancer(pagina):
        log.info("filtros disponíveis: %s", rotulo)
    return 0


def testar_telegram():
    """Envia uma mensagem de exemplo no formato real do alerta. Código de saída: 0 ok, 1 falhou."""
    if not telegram.configurado():
        log.error("TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID não definidos")
        return 1
    exemplo = {
        "id": "teste", "titulo": "Mensagem de teste do agente 99freelas", "url": "https://www.99freelas.com.br/projects",
        "pontos": 0, "orcamento": 300, "proposta": "Este é um exemplo do texto da proposta que chegará aqui.",
        "meta": {"categoria": "", "nivel": "", "propostas": 3, "interessados": 5},
        "avaliacao": {"nota": 8, "nota_final": 8, "penalidade": 0, "prazo_dias": 5,
                      "resumo": "Alerta de teste: se você leu isto, o Telegram está funcionando.",
                      "riscos": [], "valor": 300, "proposta": ""},
    }
    if telegram.enviar(exemplo):
        log.info("mensagem de teste enviada ao Telegram")
        return 0
    log.error("o Telegram não aceitou a mensagem de teste (veja o erro acima)")
    return 1
