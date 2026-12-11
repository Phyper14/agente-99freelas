"""Carrega e valida config.json. Segredos vêm só de variáveis de ambiente, nunca do arquivo."""
import json
from pathlib import Path

PADROES = {
    "filtros_logado": {},
    "ignorar_com_proposta": True,
    "ignorar_visualizados": False,
    "paginas": 3,
    "pausa_segundos": 3,
    "nota_minima": 3,
    "max_propostas": 15,
    # destaque de escopos curtos: boa chance de fechar rápido e ganhar a primeira avaliação (valor_max 0 desliga)
    "escopo_curto": {"valor_max": 1500, "prazo_max_dias": 10, "nota_minima": 5},
    "listagens_extras": [],  # outras listagens (ex.: outra categoria), mesmo formato de url_listagem
    "max_requisicoes": 40,  # teto de páginas baixadas por rodada: o site bloqueia (429) quem exagera
    "concorrencia": {"valor_alto": 0},  # projeto a partir deste valor (R$) perde um nível de penalidade; 0 desliga
    # lê a média de valor/prazo das propostas (só logado) e limita a sugestão da IA a `teto` vezes essa média
    "mercado": {"ativo": True, "teto": 1.3},
    "ia": {"ativa": True, "provedor": "anthropic", "modelo": "claude-sonnet-5-5", "modelo_codex": "",
           "max_avaliacoes": 15},
    "alerta": {"ativo": True, "nota_ia_minima": 7, "pontos_minimos": 8, "idade_max_horas": 72, "max_por_rodada": 5,
               "relatorio_diario": True,  # liga/desliga o resumo periódico (o nome vem de quando era de 24 h)
               "relatorio_horas": 6,  # intervalo do resumo e janela de projetos que ele cobre
               "conta_premium": False},  # False: projeto exclusivo de premium fica de fora até abrir
}


PROVEDORES_IA = {"anthropic", "gemini", "codex"}


class ConfigError(ValueError):
    pass


def _mesclar(base, extra):
    saida = dict(base)
    for k, v in extra.items():
        saida[k] = _mesclar(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return saida


def validar(cfg):
    extras = cfg.get("listagens_extras")
    if not isinstance(extras, list):
        raise ConfigError("listagens_extras deve ser uma lista de URLs")
    for rotulo, url in [("url_listagem", cfg.get("url_listagem"))] + [("listagens_extras", u) for u in extras]:
        if not isinstance(url, str) or "{pagina}" not in url or "{termo}" not in url:
            raise ConfigError(f"{rotulo} deve conter {{termo}} e {{pagina}}")
        if not url.startswith("https://"):
            raise ConfigError(f"{rotulo} deve usar https://")
    horas = cfg["alerta"]["relatorio_horas"]
    if isinstance(horas, bool) or not isinstance(horas, (int, float)) or horas <= 0:
        raise ConfigError("alerta.relatorio_horas deve ser um número maior que 0")
    perfil = cfg.get("perfil")
    if not isinstance(perfil, dict):
        raise ConfigError("perfil ausente")
    for campo in ("nome", "apresentacao"):
        if not isinstance(perfil.get(campo), str) or not perfil[campo].strip():
            raise ConfigError(f"perfil.{campo} obrigatório")
    hab = perfil.get("habilidades")
    if not isinstance(hab, dict) or not hab or not all(isinstance(v, (int, float)) for v in hab.values()):
        raise ConfigError("perfil.habilidades deve mapear habilidade -> peso numérico")
    for campo in ("valor_hora", "horas_padrao", "minimo"):
        if not isinstance(perfil.get(campo, 1), (int, float)) or perfil.get(campo, 1) <= 0:
            raise ConfigError(f"perfil.{campo} deve ser número positivo")
    if cfg["ia"]["provedor"] not in PROVEDORES_IA:
        raise ConfigError(f"ia.provedor deve ser um de {sorted(PROVEDORES_IA)}")
    if not isinstance(cfg["ia"]["modelo"], str) or not cfg["ia"]["modelo"].strip():
        raise ConfigError("ia.modelo obrigatório")
    if not isinstance(cfg["paginas"], int) or cfg["paginas"] < 1:
        raise ConfigError("paginas deve ser inteiro >= 1")
    if not isinstance(cfg["max_requisicoes"], int) or cfg["max_requisicoes"] < 1:
        raise ConfigError("max_requisicoes deve ser inteiro >= 1")
    valor_alto = cfg["concorrencia"].get("valor_alto")
    if isinstance(valor_alto, bool) or not isinstance(valor_alto, (int, float)) or valor_alto < 0:
        raise ConfigError("concorrencia.valor_alto deve ser número >= 0")
    mercado = cfg["mercado"]
    teto = mercado.get("teto")
    if not isinstance(mercado.get("ativo"), bool) or isinstance(teto, bool) or not isinstance(teto, (int, float)) or teto < 1:
        raise ConfigError("mercado deve ter ativo (true/false) e teto (número >= 1)")
    for campo, regra in cfg["escopo_curto"].items():
        if campo not in ("valor_max", "prazo_max_dias", "nota_minima") or isinstance(regra, bool) \
                or not isinstance(regra, (int, float)) or regra < 0:
            raise ConfigError(f"escopo_curto.{campo} inválido (valor_max, prazo_max_dias e nota_minima: número >= 0)")
    if cfg["pausa_segundos"] < 1:
        raise ConfigError("pausa_segundos deve ser >= 1 (respeite o site)")
    return cfg


def carregar(caminho):
    try:
        bruto = json.loads(Path(caminho).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"{caminho} não encontrado (copie config.exemplo.json para config.json e edite)") from None
    except json.JSONDecodeError as e:
        raise ConfigError(f"{caminho} inválido: {e}") from None
    if not isinstance(bruto, dict):
        raise ConfigError("config.json deve ser um objeto")
    return validar(_mesclar(PADROES, bruto))
