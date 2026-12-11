"""Pontuação por palavras-chave e orçamento-base (heurística, sem rede)."""
import math
import re
import unicodedata


def sem_acento(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn").lower()


def _contem(texto, termo):
    """Casa a palavra inteira, com plural simples ('r' não casa dentro de 'programação')."""
    return re.search(rf"(?<!\w){re.escape(sem_acento(termo))}(?:e?s)?(?!\w)", texto) is not None


def pontuar(pr, perfil):
    t = sem_acento(pr["texto"])
    pts, motivos = 0, []
    for hab, peso in perfil["habilidades"].items():
        if _contem(t, hab):
            pts += peso
            motivos.append(f"+{peso} {hab}")
    for neg in perfil.get("evitar", []):
        if _contem(t, neg):
            pts -= 10
            motivos.append(f"-10 {neg}")
    propostas = pr["meta"]["propostas"]
    if propostas is not None:
        if propostas <= 5:
            pts += 2
            motivos.append("+2 poucas propostas")
        elif propostas >= 25:
            pts -= 2
            motivos.append("-2 muito disputado")
    pr["pontos"], pr["motivos"] = pts, motivos
    return pts


def achar_valores(texto):
    vals = []
    for m in re.finditer(r"R\$\s*(\d+(?:\.\d{3})*(?:,\d{1,2})?)", texto):
        vals.append(float(m.group(1).replace(".", "").replace(",", ".")))
    return vals


def sugerir_orcamento(pr, perfil):
    base = round(perfil.get("horas_padrao", 5) * perfil.get("valor_hora", 50), -1)
    minimo = perfil.get("minimo", 30)
    vals = achar_valores(pr["texto"])
    if vals:
        cliente = max(vals)
        pr["valor_cliente"] = cliente
        # Cliente citou valor: ancora nele (5% abaixo se ele paga mais que seu preço-base;
        # senão, seu preço-base limitado a +10% do que ele diz pagar).
        alvo = cliente * 0.95 if cliente >= base else min(base, cliente * 1.1)
        return max(round(alvo, -1), minimo)
    pr["valor_cliente"] = None
    return max(base, minimo)


# (propostas a partir de, pontos descontados): a IA lê o texto, mas subestima a disputa.
FAIXAS_CONCORRENCIA = ((200, 3), (100, 2), (50, 1))


def penalidade_concorrencia(propostas):
    if propostas is None:
        return 0
    return next((pen for limite, pen in FAIXAS_CONCORRENCIA if propostas >= limite), 0)


def escopo_curto(avaliacao, regra):
    """Valor e prazo pequenos e nota aceitável: bom para fechar rápido e ganhar a primeira avaliação.
    Precisa dos dois números da IA; sem eles (ou sem IA) não há como afirmar. valor_max 0 desliga:
    nenhum valor positivo cabe nele."""
    if not avaliacao:
        return False
    valor, prazo = avaliacao.get("valor"), avaliacao.get("prazo_dias")
    if not valor or not prazo:
        return False
    return (valor <= regra["valor_max"] and prazo <= regra["prazo_max_dias"]
            and avaliacao["nota_final"] >= regra["nota_minima"])


def aplicar_concorrencia(avaliacao, propostas, valor_alto=0):
    """Preenche penalidade e nota_final (nunca abaixo de 0) na avaliação da IA.

    Projeto de valor alto atrai propostas genéricas em massa, e uma proposta específica ainda se destaca:
    a partir de `valor_alto` (R$) a penalidade cai um nível. 0 desliga o alívio."""
    penalidade = penalidade_concorrencia(propostas)
    valor = avaliacao.get("valor")
    if valor_alto and valor and valor >= valor_alto:
        penalidade = max(0, penalidade - 1)
    avaliacao["penalidade"] = penalidade
    avaliacao["nota_final"] = max(0, avaliacao["nota"] - avaliacao["penalidade"])
    return avaliacao


def limites_do_mercado(mercado, teto, minimo):
    """Teto de valor e de prazo para competir: `teto` vezes a média das propostas, com o piso do perfil."""
    # Dezena para baixo: o orçamento é arredondado à dezena e não pode passar do teto.
    return {**mercado, "valor_max": max(round(minimo), math.floor(mercado["valor"] * teto / 10) * 10),
            "dias_max": max(1, math.ceil(mercado["dias"] * teto))}


def limitar_ao_mercado(avaliacao, mercado):
    """Valor e prazo da IA acima do teto do mercado são cortados; o original fica em valor_ia/prazo_ia.
    O texto da proposta já nasce com o teto no prompt, então o corte é a rede de segurança e vira aviso."""
    if not mercado:
        return avaliacao
    cortes = []
    if avaliacao.get("valor") and avaliacao["valor"] > mercado["valor_max"]:
        avaliacao["valor_ia"], avaliacao["valor"] = avaliacao["valor"], mercado["valor_max"]
        cortes.append("valor")
    if avaliacao.get("prazo_dias") and avaliacao["prazo_dias"] > mercado["dias_max"]:
        avaliacao["prazo_ia"], avaliacao["prazo_dias"] = avaliacao["prazo_dias"], mercado["dias_max"]
        cortes.append("prazo")
    if cortes:
        avaliacao["riscos"].append(f"Revisar: {' e '.join(cortes)} cortado(s) na média do mercado; confira o texto da proposta")
    return avaliacao
