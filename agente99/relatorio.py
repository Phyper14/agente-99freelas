"""Relatório HTML para revisão e cópia das propostas. Arquivo único, sem recursos externos: abre
offline, no celular (chega pelo Telegram) e no desktop."""
import html
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

FUSO_BRASIL = timezone(timedelta(hours=-3))
NOTA_FORTE, NOTA_MEDIA = 7, 5

# Tokens semânticos: claro e escuro definidos juntos; todos os pares de texto >= 4.5:1.
ESTILO = """
:root{color-scheme:light dark;--bg:#f4f5f7;--card:#fff;--texto:#14181f;--suave:#4b5563;--borda:#d5dae1;
--link:#1d4ed8;--foco:#1d4ed8;--forte-bg:#e3f4e8;--forte:#14532d;--media-bg:#fdf0c8;--media:#713f12;
--baixa-bg:#e9ecf0;--baixa:#374151;--risco:#9a1b1b;--campo:#fff;--botao:#1d4ed8;--botao-texto:#fff}
@media (prefers-color-scheme:dark){:root{--bg:#0e1117;--card:#171c25;--texto:#e8ebf0;--suave:#aab3c0;
--borda:#2b3340;--link:#93b4ff;--foco:#93b4ff;--forte-bg:#123222;--forte:#8de8ad;--media-bg:#3a2d0b;
--media:#f6d46b;--baixa-bg:#252c37;--baixa:#cbd3de;--risco:#fca5a5;--campo:#0f141b;--botao:#93b4ff;
--botao-texto:#0e1117}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--texto);font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:760px;margin:0 auto;padding:1rem 1rem 3rem}
h1{font-size:1.4rem;line-height:1.25;margin:.5rem 0 .2rem;text-wrap:balance}
.sub{color:var(--suave);margin:0 0 1rem;font-size:.9rem}
.resumo{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:.6rem;margin:0 0 1.2rem}
.resumo div{background:var(--card);border:1px solid var(--borda);border-radius:12px;padding:.6rem .8rem}
.resumo dt{color:var(--suave);font-size:.78rem}
.resumo dd{margin:0;font-size:1.35rem;font-weight:650;font-variant-numeric:tabular-nums}
.card{background:var(--card);border:1px solid var(--borda);border-radius:14px;padding:1rem;margin:0 0 .9rem}
.topo{display:flex;gap:.8rem;align-items:flex-start}
.nota{flex:none;min-width:3.6rem;text-align:center;border-radius:12px;padding:.35rem .4rem}
.nota strong{display:block;font-size:1.6rem;line-height:1.1;font-variant-numeric:tabular-nums}
.nota small{display:block;font-size:.72rem}
.nota-forte{background:var(--forte-bg);color:var(--forte)} .nota-media{background:var(--media-bg);color:var(--media)}
.nota-baixa{background:var(--baixa-bg);color:var(--baixa)}
h2{font-size:1.05rem;line-height:1.3;margin:0;overflow-wrap:anywhere}
a{color:var(--link)}
.chips{display:flex;flex-wrap:wrap;gap:.35rem;margin:.5rem 0 0;padding:0;list-style:none}
.chip{display:inline-flex;align-items:center;gap:.3rem;background:var(--baixa-bg);color:var(--baixa);
border-radius:999px;padding:.15rem .6rem;font-size:.8rem}
.chip.ok{background:var(--forte-bg);color:var(--forte)}
.chip.curto{background:var(--media-bg);color:var(--media);font-weight:600}
.chip svg{width:14px;height:14px;flex:none}
.desconto{color:var(--suave);font-size:.85rem;margin:.6rem 0 0}
.texto{margin:.7rem 0 0}
.riscos{margin:.6rem 0 0;padding:0;list-style:none;color:var(--risco);font-size:.9rem}
.riscos li{display:flex;gap:.4rem;margin:.2rem 0}
.riscos svg{width:16px;height:16px;flex:none;margin-top:.2rem}
.valores{display:flex;flex-wrap:wrap;gap:.4rem 1.4rem;margin:.9rem 0 0;font-size:.95rem}
.valores dt{display:inline;color:var(--suave)} .valores dd{display:inline;margin:0 0 0 .3rem;font-weight:650}
.valores div{white-space:nowrap}
details{margin:.7rem 0 0;border-top:1px solid var(--borda);padding-top:.5rem}
summary{cursor:pointer;min-height:44px;display:flex;align-items:center;color:var(--suave);font-size:.9rem}
.desc{color:var(--suave);font-size:.92rem;margin:.2rem 0 0;white-space:pre-line;overflow-wrap:anywhere}
textarea{width:100%;font:inherit;font-size:.95rem;padding:.6rem;border:1px solid var(--borda);border-radius:8px;
background:var(--campo);color:var(--texto)}
.acoes{display:flex;flex-wrap:wrap;gap:.5rem;margin-top:.9rem}
.acoes a,.acoes button{display:inline-flex;align-items:center;justify-content:center;min-height:44px;
padding:0 1rem;border-radius:10px;font:inherit;font-weight:600;text-decoration:none;cursor:pointer}
.acoes button{border:0;background:var(--botao);color:var(--botao-texto)}
.acoes a{border:1px solid var(--borda);color:var(--link)}
:focus-visible{outline:3px solid var(--foco);outline-offset:2px}
#aviso{position:absolute;left:-9999px}
.vazio{color:var(--suave)}
@media (prefers-reduced-motion:no-preference){.acoes button{transition:opacity .15s}.acoes button:active{opacity:.8}}
"""

ICONE_OK = ('<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            'stroke-linejoin="round" aria-hidden="true"><path d="m4 10.5 4 4 8-9"/></svg>')
ICONE_INFO = ('<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
              'aria-hidden="true"><circle cx="10" cy="10" r="7.5"/><path d="M10 9v5M10 6.5v.01"/></svg>')
ICONE_ALERTA = ('<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
                'stroke-linejoin="round" aria-hidden="true"><path d="M10 3 2.5 16.5h15z"/><path d="M10 8v4M10 14.5v.01"/></svg>')

SCRIPT = """
const aviso=document.getElementById('aviso');
document.querySelectorAll('.copiar').forEach(function(b){
  b.hidden=false;
  b.addEventListener('click',async function(){
    const campo=b.closest('article').querySelector('textarea'),rotulo=b.textContent;
    try{await navigator.clipboard.writeText(campo.value)}catch(e){campo.select();document.execCommand('copy')}
    b.textContent='Copiado';aviso.textContent='Proposta copiada';
    setTimeout(function(){b.textContent=rotulo;aviso.textContent=''},2000);
  });
});
"""


def nota_texto(ia):
    """'7/10', ou '7/10 (9 - 2 de concorrência)' quando houve desconto."""
    if ia["penalidade"]:
        return f"{ia['nota_final']}/10 ({ia['nota']} - {ia['penalidade']} de concorrência)"
    return f"{ia['nota_final']}/10"


def brl(valor):
    return "R$ " + f"{valor:,.0f}".replace(",", ".")


def _faixa(nota):
    return "forte" if nota >= NOTA_FORTE else "media" if nota >= NOTA_MEDIA else "baixa"


def _selo(pr, ia):
    """Quadro da nota. Sem IA, mostra a pontuação por palavras-chave (outra escala, rótulo próprio)."""
    if not ia:
        return (f'<div class="nota nota-baixa"><strong>{pr["pontos"]}</strong><small>pts</small></div>', "")
    nota = ia["nota_final"]
    return (f'<div class="nota nota-{_faixa(nota)}" role="img" aria-label="Nota {nota} de 10">'
            f'<strong>{nota}</strong><small>de 10</small></div>',
            f'<p class="desconto">Nota da IA {ia["nota"]} − {ia["penalidade"]} de concorrência</p>'
            if ia["penalidade"] else "")


def _card(pr):
    e = html.escape
    ia = pr.get("avaliacao")
    selo, desconto = _selo(pr, ia)
    chips = []
    if pr["meta"]["propostas"] is not None:
        chips.append(f'<li class="chip">{pr["meta"]["propostas"]} propostas</li>')
    if pr.get("escopo_curto"):
        chips.append('<li class="chip curto">Escopo curto: bom para a primeira avaliação</li>')
    if pr.get("situacao"):
        ok = pr.get("alertado")
        chips.append(f'<li class="chip{" ok" if ok else ""}">{ICONE_OK if ok else ICONE_INFO}{e(pr["situacao"])}</li>')
    if pr.get("valor_cliente"):
        chips.append(f'<li class="chip">cliente cita {brl(pr["valor_cliente"])}</li>')
    resumo = f'<p class="texto">{e(ia["resumo"])}</p>' if ia and ia["resumo"] else ""
    riscos = ""
    if ia and ia["riscos"]:
        itens = "".join(f"<li>{ICONE_ALERTA}<span>{e(r)}</span></li>" for r in ia["riscos"])
        riscos = f'<ul class="riscos" aria-label="Riscos">{itens}</ul>'
    prazo = (f'<div><dt>Prazo</dt><dd>{ia["prazo_dias"]} dias</dd></div>' if ia and ia["prazo_dias"] else "")
    mercado = ""
    if "mercado" in pr:
        m = pr["mercado"]
        mercado = (f'<div><dt>Média dos concorrentes</dt><dd>{brl(m["valor"])} · {m["dias"]} dias</dd></div>' if m
                   else '<div><dt>Média dos concorrentes</dt><dd>indisponível</dd></div>')
        if ia and ia.get("valor_ia"):
            mercado += f'<div><dt>IA sugeria</dt><dd>{brl(ia["valor_ia"])}{f" · {ia["prazo_ia"]} dias" if ia.get("prazo_ia") else ""}</dd></div>'
    motivos = f'<p class="desc">Palavras-chave: {e(" · ".join(pr["motivos"]))}</p>' if pr["motivos"] else ""
    return f"""
<article class="card" aria-labelledby="p-{e(str(pr['id']))}">
  <div class="topo">{selo}
    <div><h2 id="p-{e(str(pr['id']))}"><a href="{e(pr['url'])}" target="_blank" rel="noopener noreferrer">{e(pr['titulo'])}</a></h2>
      <ul class="chips">{''.join(chips)}</ul></div></div>
  {desconto}{resumo}{riscos}
  <dl class="valores"><div><dt>Orçamento sugerido</dt><dd>{brl(pr['orcamento'])}</dd></div>{prazo}{mercado}</dl>
  <details><summary>Descrição do cliente</summary><p class="desc">{e(pr['descricao'][:800])}</p>{motivos}</details>
  <details><summary>Proposta pronta (editável)</summary>
    <textarea rows="10" aria-label="Texto da proposta">{e(pr['proposta'])}</textarea></details>
  <div class="acoes"><button type="button" class="copiar" hidden>Copiar proposta</button>
    <a href="{e(pr['url'])}" target="_blank" rel="noopener noreferrer">Abrir no 99freelas</a></div>
</article>"""


def _resumo(itens):
    com_ia = [p["avaliacao"]["nota_final"] for p in itens if p.get("avaliacao")]
    melhor = f"{max(com_ia)}/10" if com_ia else "—"
    alertados = sum(1 for p in itens if p.get("alertado"))
    curtos = sum(1 for p in itens if p.get("escopo_curto"))
    return (f'<dl class="resumo"><div><dt>Projetos</dt><dd>{len(itens)}</dd></div>'
            f'<div><dt>Alertados</dt><dd>{alertados}</dd></div>'
            f'<div><dt>Escopo curto</dt><dd>{curtos}</dd></div>'
            f'<div><dt>Melhor nota</dt><dd>{melhor}</dd></div></dl>')


def gerar(itens, caminho, agora=None):
    quando = datetime.fromtimestamp(agora if agora is not None else time.time(), FUSO_BRASIL)
    corpo = "\n".join(_card(p) for p in itens) or '<p class="vazio">Nenhum projeto novo acima da nota mínima.</p>'
    doc = f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>Projetos 99freelas</title><style>{ESTILO}</style></head><body><main>
<h1>Projetos do 99freelas</h1>
<p class="sub">Gerado em {quando:%d/%m às %H:%M} · rascunhos para você revisar antes de enviar pelo site</p>
{_resumo(itens)}
<div id="aviso" role="status" aria-live="polite"></div>
{corpo}
</main><script>{SCRIPT}</script></body></html>"""
    Path(caminho).write_text(doc, encoding="utf-8")


def sem_nota_md(itens, perfil):
    """Texto completo dos projetos que a IA não avaliou, pronto para colar numa conversa com um assistente."""
    habilidades = ", ".join(perfil["habilidades"])
    partes = [
        "# Projetos do 99freelas sem nota da IA\n",
        "Avalie cada projeto de 0 a 10 para o perfil abaixo, aponte riscos, o valor e o prazo que você "
        "cobraria, e escreva uma proposta curta e específica (sem inventar experiência).\n",
        f"**Perfil:** {perfil['apresentacao']}\n",
        f"**Habilidades:** {habilidades}. Valor/hora: R$ {perfil.get('valor_hora', 0)}.\n",
    ]
    for pr in itens:
        meta = pr["meta"]
        partes.append(
            f"---\n\n## {pr['titulo']}\n\n- Link: {pr['url']}\n- Propostas: {meta['propostas']} · "
            f"Interessados: {meta['interessados']} · {meta['categoria']} · {meta['nivel']}\n"
            f"- Pontos por palavra-chave: {pr['pontos']}\n\n{pr['descricao']}\n")
    return "\n".join(partes)


def proposta_modelo(pr, perfil, valor):
    # O .replace vale só para o número: literais vizinhos viram uma string única e trocariam também
    # as vírgulas do texto da apresentação.
    valor_br = f"{valor:,.0f}".replace(",", ".")
    return (
        f"Olá! Li com atenção o projeto \"{pr['titulo']}\" e consigo te ajudar.\n\n"
        f"{perfil['apresentacao']}\n\n"
        "Para entregar com qualidade, eu faria assim: [descreva em 2 ou 3 passos o que vai fazer]. "
        f"Prazo estimado: [X dias]. Valor: R$ {valor_br}.\n\n"
        "Antes de começar, tenho uma pergunta: [pergunta específica sobre o escopo].\n\n"
        f"Abraço,\n{perfil['nome']}"
    )
