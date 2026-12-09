"""Relatório HTML para revisão e cópia das propostas."""
import html
from pathlib import Path

ESTILO = """
body{font:16px/1.5 system-ui,sans-serif;max-width:820px;margin:2rem auto;padding:0 1rem;color:#1a1a1a}
article{border:1px solid #ddd;border-radius:10px;padding:1rem 1.2rem;margin:1rem 0}
h2{font-size:1.1rem;margin:0} h3{font-size:1rem;margin:.8rem 0 .3rem}
.pts{background:#e8f5e9;color:#1b5e20;border-radius:20px;padding:2px 10px;font-size:.8rem;margin-left:.5rem}
.meta{color:#666;font-size:.85rem;margin:.3rem 0} .desc{color:#333} .risco{color:#b3261e;font-size:.9rem}
textarea{width:100%;box-sizing:border-box;font:inherit;padding:.6rem;border:1px solid #ccc;border-radius:6px}
"""


def nota_texto(ia):
    """'7/10', ou '7/10 (9 - 2 de concorrência)' quando houve desconto."""
    if ia["penalidade"]:
        return f"{ia['nota_final']}/10 ({ia['nota']} - {ia['penalidade']} de concorrência)"
    return f"{ia['nota_final']}/10"


def _card(pr):
    e = html.escape
    ia = pr.get("avaliacao")
    selo = f"IA {nota_texto(ia)} · {pr['pontos']} pts" if ia else f"{pr['pontos']} pts"
    extras = []
    if pr["meta"]["propostas"] is not None:
        extras.append(f"propostas: {pr['meta']['propostas']}")
    if pr.get("valor_cliente"):
        extras.append(f"cliente cita R$ {pr['valor_cliente']:.0f}")
    situacao = f"<p class='meta'><b>{e(pr['situacao'])}</b></p>" if pr.get("situacao") else ""
    resumo = f"<p class='desc'><b>Resumo:</b> {e(ia['resumo'])}</p>" if ia and ia["resumo"] else ""
    riscos = f"<p class='risco'>⚠ {e('; '.join(ia['riscos']))}</p>" if ia and ia["riscos"] else ""
    prazo = f" · prazo {ia['prazo_dias']} dias" if ia and ia["prazo_dias"] else ""
    return f"""
<article>
  <h2><a href="{e(pr['url'])}" target="_blank" rel="noopener noreferrer">{e(pr['titulo'])}</a>
      <span class="pts">{selo}</span></h2>
  <p class="meta">{e(' · '.join(pr['motivos'] + extras))}</p>
  {situacao}{resumo}{riscos}
  <p class="desc">{e(pr['descricao'][:500])}</p>
  <h3>Orçamento sugerido: R$ {pr['orcamento']:.0f}{prazo}</h3>
  <textarea rows="9" onclick="this.select()">{e(pr['proposta'])}</textarea>
</article>"""


def gerar(itens, caminho):
    corpo = "\n".join(_card(p) for p in itens) or "<p>Nenhum projeto novo acima da nota mínima.</p>"
    doc = f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<title>Projetos 99freelas</title><style>{ESTILO}</style></head><body>
<h1>Projetos novos ({len(itens)})</h1>
<p>Rascunhos para você revisar. Clique na caixa para selecionar o texto, copie e envie pelo site.</p>
{corpo}</body></html>"""
    Path(caminho).write_text(doc, encoding="utf-8")


def proposta_modelo(pr, perfil, valor):
    return (
        f"Olá! Li com atenção o projeto \"{pr['titulo']}\" e consigo te ajudar.\n\n"
        f"{perfil['apresentacao']}\n\n"
        "Para entregar com qualidade, eu faria assim: [descreva em 2 ou 3 passos o que vai fazer]. "
        f"Prazo estimado: [X dias]. Valor: R$ {valor:,.0f}".replace(",", ".") + ".\n\n"
        "Antes de começar, tenho uma pergunta: [pergunta específica sobre o escopo].\n\n"
        f"Abraço,\n{perfil['nome']}"
    )
