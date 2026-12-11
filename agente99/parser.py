"""Extrai projetos da listagem HTML do 99freelas, sem depender de classes CSS."""
import re
from html import unescape
from html.parser import HTMLParser

BASE = "https://www.99freelas.com.br"
PROJ_RE = re.compile(r"/project/[a-z0-9\-]+-(\d+)")
# Cabeçalho do card: "<categoria> | <nível> | Publicado: | ... | Propostas: N | Interessados: M"
META_RE = re.compile(
    r"^(?P<categoria>.*?)\s*\|\s*(?P<nivel>Iniciante|Intermediário|Especialista)\s*\|.*?"
    r"Propostas:\s*(?P<propostas>\d+)\s*\|\s*Interessados:\s*(?P<interessados>\d+)\s*",
    re.IGNORECASE,
)


# <img alt="Projeto exclusivo" title="Projeto Exclusivo. Ficará disponível para todos os profissionais em 23h43m24s.">
EXCLUSIVO_RE = re.compile(r"em\s+(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?\s*\.?\s*$")


MERCADO_RE = re.compile(
    r"Valor médio das propostas:\s*R\$\s*(?P<valor>\d+(?:\.\d{3})*(?:,\d{1,2})?)\s*"
    r"Duração média estimada:\s*(?P<dias>\d+)\s*dias?")


def extrair_mercado(html_texto):
    """Média de valor (R$) e de prazo (dias) das propostas, da página de enviar proposta
    (/project/bid/...), que só mostra isso logado. None se o bloco não existir."""
    texto = " ".join(unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(script|style).*?</\1>", " ", html_texto))).split())
    m = MERCADO_RE.search(texto)
    if not m:
        return None
    return {"valor": float(m["valor"].replace(".", "").replace(",", ".")), "dias": int(m["dias"])}


class No:
    __slots__ = ("tag", "attrs", "filhos", "pai")

    def __init__(self, tag, attrs, pai):
        self.tag, self.attrs, self.pai = tag, dict(attrs), pai
        self.filhos = []


class Arvore(HTMLParser):
    VAZIAS = {"br", "img", "hr", "input", "meta", "link", "source", "wbr"}
    IGNORAR = {"script", "style", "noscript", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.raiz = No("root", [], None)
        self.atual = self.raiz
        self._ign = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.IGNORAR:
            self._ign += 1
        n = No(tag, attrs, self.atual)
        self.atual.filhos.append(n)
        if tag not in self.VAZIAS:
            self.atual = n

    def handle_endtag(self, tag):
        if tag in self.IGNORAR and self._ign:
            self._ign -= 1
        n = self.atual
        while n is not None and n.tag != tag:
            n = n.pai
        if n is not None and n.pai is not None:
            self.atual = n.pai

    def handle_data(self, data):
        if not self._ign and data.strip():
            self.atual.filhos.append(data)


def texto_de(no):
    partes = []

    def rec(n):
        for f in n.filhos:
            if isinstance(f, str):
                partes.append(f.strip())
            elif f.tag not in Arvore.IGNORAR:
                rec(f)

    rec(no)
    return re.sub(r"\s+", " ", " ".join(partes)).strip()


def links_projeto(no, saida):
    for f in no.filhos:
        if isinstance(f, str):
            continue
        if f.tag == "a" and PROJ_RE.search(f.attrs.get("href", "")):
            saida.append(f)
        links_projeto(f, saida)


def _ids_no_bloco(no):
    achados = []
    links_projeto(no, achados)
    return {PROJ_RE.search(a.attrs["href"]).group(1) for a in achados}


def _publicado_em(no):
    """Epoch (segundos) do primeiro <b class="datetime" cp-datetime=ms>: a data de publicação."""
    for f in no.filhos:
        if isinstance(f, str):
            continue
        if "datetime" in f.attrs.get("class", "").split():
            bruto = f.attrs.get("cp-datetime", "")
            if bruto.isdigit():
                return int(bruto) // 1000
        achado = _publicado_em(f)
        if achado is not None:
            return achado
    return None


def _exclusivo_s(no):
    """Segundos até o projeto abrir para todos; None se não é exclusivo (premium)."""
    for f in no.filhos:
        if isinstance(f, str):
            continue
        if f.tag == "img" and f.attrs.get("alt", "").strip().lower() == "projeto exclusivo":
            m = EXCLUSIVO_RE.search(f.attrs.get("title", "").strip())
            h, mi, s = (int(g or 0) for g in m.groups()) if m else (0, 0, 0)
            # sem tempo legível, assume-se exclusivo por tempo indeterminado (1 s a mais que nada)
            return h * 3600 + mi * 60 + s or 1
        achado = _exclusivo_s(f)
        if achado is not None:
            return achado
    return None


def _separar_cabecalho(corpo, titulo):
    """Devolve (meta, descricao) a partir do texto do card."""
    sem_titulo = corpo.replace(titulo, "", 1).strip()
    m = META_RE.match(sem_titulo)
    meta = {"categoria": "", "nivel": "", "propostas": None, "interessados": None}
    if m:
        meta = {
            "categoria": m.group("categoria").strip(),
            "nivel": m.group("nivel").lower(),
            "propostas": int(m.group("propostas")),
            "interessados": int(m.group("interessados")),
        }
        sem_titulo = sem_titulo[m.end():]
    descricao = sem_titulo.split(" Cliente: ", 1)[0].strip()
    return meta, descricao


def extrair_projetos(html_texto):
    """Acha links /project/slug-ID e sobe até o maior bloco que ainda contém só aquele projeto."""
    arv = Arvore()
    arv.feed(html_texto)
    anchors = []
    links_projeto(arv.raiz, anchors)
    vistos, projetos = set(), []
    for a in anchors:
        pid = PROJ_RE.search(a.attrs["href"]).group(1)
        titulo = texto_de(a)
        if pid in vistos or not titulo:
            continue
        vistos.add(pid)
        bloco = a
        while bloco.pai is not None and bloco.pai.tag != "root":
            if len(_ids_no_bloco(bloco.pai)) > 1:
                break
            bloco = bloco.pai
        corpo = texto_de(bloco)
        meta, descricao = _separar_cabecalho(corpo, titulo)
        href = a.attrs["href"].split("?")[0]
        projetos.append({
            "id": pid,
            "titulo": titulo,
            "url": href if href.startswith("http") else BASE + href,
            "texto": corpo,
            "descricao": descricao,
            "meta": meta,
            "publicado_em": _publicado_em(bloco),
            "exclusivo_s": _exclusivo_s(bloco),
        })
    return projetos
