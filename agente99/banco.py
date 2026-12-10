"""Memória de projetos já vistos e alertas já enviados (SQLite)."""
import json
import sqlite3
import time


def abrir(caminho):
    db = sqlite3.connect(caminho)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS vistos (id TEXT PRIMARY KEY, titulo TEXT, url TEXT, quando INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS avisos (chave TEXT PRIMARY KEY, quando INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS resumo (id TEXT PRIMARY KEY, quando INTEGER, dados TEXT)")
    colunas = {r[1] for r in db.execute("PRAGMA table_info(vistos)")}
    if "notificado" not in colunas:
        db.execute("ALTER TABLE vistos ADD COLUMN notificado INTEGER NOT NULL DEFAULT 0")
    db.commit()
    return db


def ja_visto(db, pid):
    return db.execute("SELECT 1 FROM vistos WHERE id=?", (pid,)).fetchone() is not None


def marcar(db, pr, notificado=False):
    db.execute("INSERT OR IGNORE INTO vistos (id, titulo, url, quando, notificado) VALUES (?,?,?,?,?)",
               (pr["id"], pr["titulo"], pr["url"], int(time.time()), int(notificado)))
    db.commit()


def pode_avisar(db, chave, janela_s, agora=None):
    """True se não houve aviso desta chave na janela. Registra o aviso ao autorizar."""
    agora = int(agora if agora is not None else time.time())
    linha = db.execute("SELECT quando FROM avisos WHERE chave=?", (chave,)).fetchone()
    if linha and agora - linha[0] < janela_s:
        return False
    db.execute("INSERT OR REPLACE INTO avisos (chave, quando) VALUES (?,?)", (chave, agora))
    db.commit()
    return True


def guardar_para_resumo(db, itens, agora, reter_s=48 * 3600):
    """Guarda os candidatos da rodada; o mesmo projeto reavaliado em outra rodada substitui o anterior."""
    for p in itens:
        db.execute("INSERT OR REPLACE INTO resumo (id, quando, dados) VALUES (?,?,?)",
                   (p["id"], int(agora), json.dumps(p, default=str)))
    db.execute("DELETE FROM resumo WHERE quando < ?", (int(agora) - reter_s,))
    db.commit()


def itens_do_resumo(db, desde):
    linhas = db.execute("SELECT dados FROM resumo WHERE quando >= ? ORDER BY quando", (int(desde),)).fetchall()
    return [json.loads(d) for (d,) in linhas]
