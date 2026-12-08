import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from agente99 import app, banco, config, ia, relatorio, sessao, telegram
from agente99.parser import extrair_projetos
from agente99.pontuacao import achar_valores, pontuar, sugerir_orcamento

FIXTURE = Path(__file__).parent / "fixtures" / "listagem_real.html"
PERFIL = {"nome": "Ana", "apresentacao": "Dev.", "habilidades": {"python": 5, "r": 3},
          "evitar": ["gratuito"], "valor_hora": 50, "horas_padrao": 5, "minimo": 50}


def setUpModule():
    # Nenhum teste pode ler um .nn_cookie real do disco do desenvolvedor.
    global _patch_cookie
    _patch_cookie = mock.patch.object(sessao, "ARQUIVO_COOKIE", Path("/nao/existe/.nn_cookie"))
    _patch_cookie.start()


def tearDownModule():
    _patch_cookie.stop()


def projeto(**kw):
    base = {"id": "1", "titulo": "T", "url": "https://x/p-1", "texto": "", "descricao": "d",
            "meta": {"categoria": "c", "nivel": "", "propostas": None, "interessados": None}, "publicado_em": None}
    base.update(kw)
    return base


class Parser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ps = extrair_projetos(FIXTURE.read_text(encoding="utf-8"))

    def test_le_os_dez_projetos_da_pagina_real(self):
        # Garante que o parser segue funcionando no HTML real do site, não só em exemplo sintético.
        self.assertEqual(len(self.ps), 10)
        self.assertEqual(len({p["id"] for p in self.ps}), 10)

    def test_extrai_meta_do_cabecalho(self):
        p = next(p for p in self.ps if p["id"] == "803928")
        self.assertEqual(p["meta"], {"categoria": "Currículo & Carta de Apresentação", "nivel": "especialista",
                                     "propostas": 1, "interessados": 1})

    def test_extrai_data_de_publicacao_em_segundos(self):
        p = next(p for p in self.ps if p["id"] == "803622")
        self.assertEqual(p["publicado_em"], 1796666804)

    def test_descricao_nao_traz_cabecalho_nem_cliente(self):
        p = next(p for p in self.ps if p["id"] == "803622")
        self.assertTrue(p["descricao"].startswith("Somos a WithLis"))
        self.assertNotIn("Cliente:", p["descricao"])


class Pontuacao(unittest.TestCase):
    def test_palavra_curta_nao_casa_dentro_de_outra(self):
        p = projeto(texto="programação em java")
        pontuar(p, PERFIL)
        self.assertEqual(p["pontos"], 0)  # habilidade "r" não pode casar em "programação"

    def test_palavra_curta_nao_casa_no_fim_de_outra(self):
        p = projeto(texto="conserto de motor")
        pontuar(p, PERFIL)
        self.assertEqual(p["pontos"], 0)  # "r" no fim de "motor"

    def test_plural_simples_casa(self):
        p = projeto(texto="preciso de scripts python")
        self.assertEqual(pontuar(p, PERFIL), 5)

    def test_termo_a_evitar_penaliza(self):
        p = projeto(texto="python trabalho gratuito")
        self.assertEqual(pontuar(p, PERFIL), -5)

    def test_pouca_concorrencia_soma_e_muita_subtrai(self):
        poucos = projeto(texto="python", meta={**projeto()["meta"], "propostas": 2})
        muitos = projeto(texto="python", meta={**projeto()["meta"], "propostas": 40})
        self.assertEqual((pontuar(poucos, PERFIL), pontuar(muitos, PERFIL)), (7, 3))

    def test_valores_em_formato_brasileiro(self):
        self.assertEqual(achar_valores("de R$ 1.500,50 até R$ 300"), [1500.5, 300.0])

    def test_orcamento_ancora_no_valor_do_cliente(self):
        p = projeto(texto="pago R$ 1000")
        self.assertEqual(sugerir_orcamento(p, PERFIL), 950)

    def test_orcamento_respeita_minimo(self):
        p = projeto(texto="pago R$ 10")
        self.assertEqual(sugerir_orcamento(p, PERFIL), 50)

    def test_orcamento_sem_valor_usa_horas_vezes_valor_hora(self):
        self.assertEqual(sugerir_orcamento(projeto(), PERFIL), 250)


class Config(unittest.TestCase):
    def cfg(self, **mut):
        c = {"url_listagem": "https://s/projects?q={termo}&page={pagina}", "perfil": dict(PERFIL),
             "paginas": 1, "pausa_segundos": 3}
        c.update(mut)
        return c

    def test_rejeita_url_sem_placeholders(self):
        with self.assertRaises(config.ConfigError):
            config.validar({**config.PADROES, **self.cfg(url_listagem="https://s/projects")})

    def test_rejeita_http_puro(self):
        with self.assertRaises(config.ConfigError):
            config.validar({**config.PADROES, **self.cfg(url_listagem="http://s/{termo}{pagina}")})

    def test_rejeita_pausa_agressiva(self):
        with self.assertRaises(config.ConfigError):
            config.validar({**config.PADROES, **self.cfg(pausa_segundos=0)})

    def test_carregar_mescla_padroes_aninhados(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "c.json"
            f.write_text(json.dumps({**self.cfg(), "alerta": {"nota_ia_minima": 9}}))
            c = config.carregar(f)
        self.assertEqual(c["alerta"]["nota_ia_minima"], 9)
        self.assertTrue(c["alerta"]["ativo"])  # chave não informada mantém o padrão

    def test_json_quebrado_vira_config_error(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "c.json"
            f.write_text("{oops")
            with self.assertRaises(config.ConfigError):
                config.carregar(f)


class IA(unittest.TestCase):
    OK = {"nota": 8, "resumo": "r", "riscos": ["a"], "valor": 300, "prazo_dias": 3, "proposta": "Olá"}

    def test_aceita_json_cercado_de_texto(self):
        d = ia._json_do_texto("claro!\n```json\n" + json.dumps(self.OK) + "\n```")
        self.assertEqual(ia.validar_avaliacao(d)["nota"], 8)

    def test_nota_fora_da_faixa_e_limitada(self):
        self.assertEqual(ia.validar_avaliacao({**self.OK, "nota": 99})["nota"], 10)

    def test_sem_proposta_ou_nota_e_invalido(self):
        self.assertIsNone(ia.validar_avaliacao({**self.OK, "proposta": "  "}))
        self.assertIsNone(ia.validar_avaliacao({"proposta": "x"}))

    def test_valor_negativo_vira_none(self):
        self.assertIsNone(ia.validar_avaliacao({**self.OK, "valor": -5})["valor"])

    def test_texto_sem_json_devolve_none(self):
        self.assertIsNone(ia._json_do_texto("sem json aqui"))

    def test_sem_chave_nao_chama_a_rede(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("urllib.request.urlopen") as u:
            self.assertIsNone(ia.avaliar(projeto(), PERFIL, "m"))
            u.assert_not_called()


class Sessao(unittest.TestCase):
    def test_pagina_de_visitante_nao_e_logada(self):
        self.assertFalse(sessao.logado(FIXTURE.read_text(encoding="utf-8")))

    def test_freelancer_logado_e_detectado(self):
        self.assertTrue(sessao.logado("var tipoUsuario = parseInt('2');"))
        self.assertFalse(sessao.logado("var tipoUsuario = parseInt('1');"))  # cliente, não freelancer

    def test_cookie_so_vai_para_o_99freelas(self):
        with mock.patch.dict(os.environ, {"NN_COOKIE": "a=b"}):
            self.assertEqual(sessao.cabecalho_para("https://www.99freelas.com.br/projects"), {"Cookie": "a=b"})
            self.assertEqual(sessao.cabecalho_para("https://evil.example/projects"), {})
            self.assertEqual(sessao.cabecalho_para("https://www.99freelas.com.br.evil.example/x"), {})

    def test_cookie_com_quebra_de_linha_e_rejeitado(self):
        with mock.patch.dict(os.environ, {"NN_COOKIE": "a=b\r\nX-Evil: 1"}):
            self.assertIsNone(sessao.cookie())

    def test_sem_cookie_nao_ha_cabecalho(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(sessao.cabecalho_para("https://www.99freelas.com.br/projects"), {})

    def test_le_cookie_do_arquivo_quando_nao_ha_variavel(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / ".nn_cookie"
            f.write_text("x=1\n")
            with mock.patch.object(sessao, "ARQUIVO_COOKIE", f), mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(sessao.cookie(), "x=1")
                with mock.patch.dict(os.environ, {"NN_COOKIE": "env=2"}):
                    self.assertEqual(sessao.cookie(), "env=2")  # a variável tem prioridade

    def test_arquivo_de_cookie_com_quebra_de_linha_e_rejeitado(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / ".nn_cookie"
            f.write_text("x=1\nX-Evil: 1")
            with mock.patch.object(sessao, "ARQUIVO_COOKIE", f), mock.patch.dict(os.environ, {}, clear=True):
                self.assertIsNone(sessao.cookie())

    def test_lista_filtros_exclusivos_de_freelancer(self):
        html_ = '<div class="outros-filtros-list-container"><p>Já visualizados</p></div>'
        self.assertEqual(sessao.filtros_de_freelancer(html_), ["Já visualizados"])


class IgnorarComSessao(unittest.TestCase):
    CFG = {"url_listagem": "https://www.99freelas.com.br/projects?q={termo}&page={pagina}", "pausa_segundos": 1,
           "ignorar_com_proposta": True, "ignorar_visualizados": False}

    def test_sem_cookie_nao_ignora_nada(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(app, "ids_com_filtro") as f:
            self.assertEqual(app._ids_a_ignorar(self.CFG, mock.Mock(arquivo=None), threading.Event()), set())
            f.assert_not_called()

    def test_com_cookie_ignora_ids_do_filtro_de_proposta_enviada(self):
        with mock.patch.dict(os.environ, {"NN_COOKIE": "a=b"}), \
                mock.patch.object(app, "ids_com_filtro", return_value={"7", "8"}) as f:
            ids = app._ids_a_ignorar(self.CFG, mock.Mock(arquivo=None), threading.Event())
        self.assertEqual(ids, {"7", "8"})
        self.assertEqual(f.call_args.args[1], "projetos-com-proposta-enviada")

    def test_visualizados_so_quando_pedido(self):
        cfg = {**self.CFG, "ignorar_visualizados": True}
        with mock.patch.dict(os.environ, {"NN_COOKIE": "a=b"}), \
                mock.patch.object(app, "ids_com_filtro", side_effect=[{"1"}, {"2"}]):
            self.assertEqual(app._ids_a_ignorar(cfg, mock.Mock(arquivo=None), threading.Event()), {"1", "2"})

    def test_ids_com_filtro_pagina_ate_vir_vazio_e_manda_o_parametro(self):
        pagina = FIXTURE.read_text(encoding="utf-8")
        urls = []

        def falso(url, parar):
            urls.append(url)
            return pagina if len(urls) == 1 else "<html></html>"

        from agente99 import coleta
        with mock.patch.object(coleta, "baixar", falso):
            ids = coleta.ids_com_filtro(self.CFG, "projetos-com-proposta-enviada", threading.Event())
        self.assertEqual(len(ids), 10)
        self.assertEqual(len(urls), 2)
        self.assertEqual(urls[0], "https://www.99freelas.com.br/projects?projetos-com-proposta-enviada=true")
        self.assertEqual(urls[1], "https://www.99freelas.com.br/projects?page=2&projetos-com-proposta-enviada=true")


class AvisoCookie(unittest.TestCase):
    def test_pode_avisar_respeita_a_janela(self):
        with tempfile.TemporaryDirectory() as d:
            db = banco.abrir(Path(d) / "v.db")
            self.assertTrue(banco.pode_avisar(db, "k", 100, agora=1000))
            self.assertFalse(banco.pode_avisar(db, "k", 100, agora=1050))
            self.assertTrue(banco.pode_avisar(db, "k", 100, agora=1100))
            self.assertTrue(banco.pode_avisar(db, "outra", 100, agora=1050))

    def _rodar(self, eventos, **kw):
        args = mock.Mock(sem_alerta=kw.get("sem_alerta", False))
        cfg = {"alerta": {"ativo": kw.get("ativo", True)}}
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(telegram, "configurado", return_value=True), \
                mock.patch.object(telegram, "avisar") as av:
            db = banco.abrir(Path(d) / "v.db")
            app._avisar_cookie(db, cfg, args, eventos)
            app._avisar_cookie(db, cfg, args, eventos)  # segunda rodada no mesmo dia
            return av.call_count

    def test_avisa_uma_vez_por_dia(self):
        self.assertEqual(self._rodar(["cookie_expirado"]), 1)

    def test_sem_evento_nao_avisa(self):
        self.assertEqual(self._rodar([]), 0)

    def test_respeita_sem_alerta_e_alerta_desligado(self):
        self.assertEqual(self._rodar(["cookie_expirado"], sem_alerta=True), 0)
        self.assertEqual(self._rodar(["cookie_expirado"], ativo=False), 0)

    def test_coleta_sinaliza_cookie_expirado(self):
        from agente99 import coleta
        cfg = {"url_listagem": "https://www.99freelas.com.br/projects?q={termo}&page={pagina}",
               "palavras_busca": [""], "pausa_segundos": 1}
        eventos = []
        with mock.patch.dict(os.environ, {"NN_COOKIE": "a=b"}), \
                mock.patch.object(coleta, "baixar", return_value=FIXTURE.read_text(encoding="utf-8")):
            coleta.coletar(cfg, 1, threading.Event(), eventos)
        self.assertEqual(eventos, ["cookie_expirado"])  # a fixture é página de visitante


class ScriptCookie(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "capturar_cookie", Path(__file__).parent.parent / "scripts" / "capturar_cookie.py")
        cls.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.mod)

    def test_monta_cabecalho_so_com_cookies_do_99freelas(self):
        cookies = [{"name": "a", "value": "1", "domain": ".99freelas.com.br"},
                   {"name": "b", "value": "2", "domain": "www.99freelas.com.br"},
                   {"name": "x", "value": "9", "domain": "evil.example"},
                   {"name": "y", "value": "9", "domain": "fake99freelas.com.br.evil.example"},
                   {"name": "z", "value": "9", "domain": "evil99freelas.com.br"},
                   {"name": "w", "value": "9", "domain": "outro.com.br"}]
        self.assertEqual(self.mod.montar_cabecalho(cookies), "a=1; b=2")

    def test_salva_com_permissao_0600(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / ".nn_cookie"
            self.mod.salvar(f, "a=1")
            self.assertEqual(f.read_text(), "a=1")
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)

    def test_corrige_permissao_de_arquivo_pre_existente(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / ".nn_cookie"
            f.write_text("velho")
            f.chmod(0o644)
            self.mod.salvar(f, "novo=1")
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)

    def test_secret_vai_por_stdin_e_nunca_na_linha_de_comando(self):
        with mock.patch.object(self.mod.subprocess, "run") as run:
            self.mod.atualizar_secret("segredo=1", "dono/repo")
        cmd, kw = run.call_args.args[0], run.call_args.kwargs
        self.assertEqual(kw["input"], "segredo=1")
        self.assertNotIn("segredo=1", cmd)
        self.assertEqual(cmd[-2:], ["--repo", "dono/repo"])


class Telegram(unittest.TestCase):
    def test_mensagem_escapa_html_do_projeto(self):
        p = projeto(titulo="<b>x</b>", pontos=3, orcamento=100, proposta="<script>", avaliacao=None)
        msg = telegram.montar_mensagem(p)
        self.assertNotIn("<script>", msg)
        self.assertIn("&lt;script&gt;", msg)

    def test_mensagem_respeita_limite_da_api(self):
        p = projeto(pontos=3, orcamento=100, proposta="x" * 9000, avaliacao=None)
        self.assertLess(len(telegram.montar_mensagem(p)), 4096)

    def test_sem_credenciais_nao_envia(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("urllib.request.urlopen") as u:
            self.assertFalse(telegram.enviar(projeto(pontos=1, orcamento=1, proposta="p", avaliacao=None)))
            u.assert_not_called()


class Alerta(unittest.TestCase):
    CFG = {"alerta": {"ativo": True, "nota_ia_minima": 7, "pontos_minimos": 8, "idade_max_horas": 72,
                      "max_por_rodada": 5}}

    def test_nota_ia_decide_quando_existe(self):
        p = projeto(pontos=99, avaliacao={"nota": 5})
        self.assertFalse(app.merece_alerta(p, self.CFG, time.time()))

    def test_sem_ia_usa_pontos(self):
        self.assertTrue(app.merece_alerta(projeto(pontos=8, avaliacao=None), self.CFG, time.time()))
        self.assertFalse(app.merece_alerta(projeto(pontos=7, avaliacao=None), self.CFG, time.time()))

    def test_projeto_antigo_nao_alerta(self):
        agora = time.time()
        velho = projeto(pontos=20, avaliacao=None, publicado_em=int(agora - 100 * 3600))
        self.assertFalse(app.merece_alerta(velho, self.CFG, agora))

    def test_limite_por_rodada(self):
        bons = [projeto(id=str(i), pontos=20, avaliacao=None) for i in range(9)]
        args = mock.Mock(arquivo=None, sem_alerta=False)
        with mock.patch.object(telegram, "configurado", return_value=True), \
                mock.patch.object(telegram, "enviar", return_value=True):
            self.assertEqual(len(app._alertar(bons, self.CFG, args)), 5)

    def test_falha_no_envio_nao_conta_como_enviado(self):
        args = mock.Mock(arquivo=None, sem_alerta=False)
        with mock.patch.object(telegram, "configurado", return_value=True), \
                mock.patch.object(telegram, "enviar", return_value=False):
            self.assertEqual(app._alertar([projeto(pontos=20, avaliacao=None)], self.CFG, args), set())


class Banco(unittest.TestCase):
    def test_marcar_e_nao_repetir(self):
        with tempfile.TemporaryDirectory() as d:
            db = banco.abrir(Path(d) / "v.db")
            self.assertFalse(banco.ja_visto(db, "1"))
            banco.marcar(db, projeto(), notificado=True)
            banco.marcar(db, projeto())  # idempotente
            self.assertTrue(banco.ja_visto(db, "1"))
            self.assertEqual(db.execute("SELECT notificado FROM vistos").fetchone()[0], 1)

    def test_migra_banco_antigo_sem_coluna(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "v.db"
            c = sqlite3.connect(p)
            c.execute("CREATE TABLE vistos (id TEXT PRIMARY KEY, titulo TEXT, url TEXT, quando INTEGER)")
            c.commit()
            c.close()
            db = banco.abrir(p)
            self.assertIn("notificado", {r[1] for r in db.execute("PRAGMA table_info(vistos)")})


class Relatorio(unittest.TestCase):
    def test_escapa_conteudo_do_projeto(self):
        p = projeto(titulo="<img src=x onerror=1>", pontos=1, motivos=[], orcamento=100,
                    proposta="</textarea><script>", avaliacao=None)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "r.html"
            relatorio.gerar([p], f)
            doc = f.read_text(encoding="utf-8")
        self.assertNotIn("<script>", doc)
        self.assertNotIn("<img src=x", doc)


class LinhaDeComando(unittest.TestCase):
    @staticmethod
    def main():
        import importlib.util
        spec = importlib.util.spec_from_file_location("agente_cli", Path(__file__).parent.parent / "agente.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.main

    def cfg_json(self):
        return json.dumps({"url_listagem": "https://s/projects?q={termo}&page={pagina}", "nota_minima": -99,
                           "perfil": {**PERFIL, "habilidades": {"marketing": 3}}})

    def test_config_inexistente_sai_com_codigo_2(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.main()(["--config", str(Path(d) / "nao.json")], base=Path(d)), 2)

    def test_usa_o_config_indicado_e_grava_saidas_na_base(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "privado.json"
            cfg.write_text(self.cfg_json())
            code = self.main()(["--config", str(cfg), "--arquivo", str(FIXTURE), "--sem-ia", "--sem-alerta"],
                               base=Path(d))
            self.assertEqual(code, 0)
            self.assertTrue((Path(d) / "relatorio.html").exists())

    def test_sem_config_na_base_usa_config_json_ao_lado(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "config.json").write_text(self.cfg_json())
            code = self.main()(["--arquivo", str(FIXTURE), "--sem-ia", "--sem-alerta"], base=Path(d))
            self.assertEqual(code, 0)


class LogsPublicos(unittest.TestCase):
    def _logs(self, ci):
        ps = {p["id"]: p for p in extrair_projetos(FIXTURE.read_text(encoding="utf-8"))}
        cfg = config.PADROES | {"nota_minima": -99, "perfil": {**PERFIL, "habilidades": {"carta": 3}},
                                "alerta": {**config.PADROES["alerta"], "ativo": False}}
        args = mock.Mock(arquivo=None, paginas=None, sem_ia=True, sem_alerta=True)
        env = {"GITHUB_ACTIONS": "true"} if ci else {}
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(app, "coletar", return_value=ps), \
                mock.patch.object(app, "_ids_a_ignorar", return_value=set()), \
                self.assertLogs("agente99", "INFO") as cap:
            app.rodar(cfg, args, Path(d), threading.Event())
        return "\n".join(cap.output)

    def test_no_ci_publico_titulos_nao_vao_para_o_log(self):
        self.assertNotIn("Redação", self._logs(ci=True))

    def test_local_mostra_os_titulos(self):
        self.assertIn("Redação", self._logs(ci=False))


class FluxoCompleto(unittest.TestCase):
    def test_projeto_com_proposta_enviada_fica_fora_do_relatorio_e_do_historico_de_novos(self):
        ps = {p["id"]: p for p in extrair_projetos(FIXTURE.read_text(encoding="utf-8"))}
        alvo = "803928"
        with tempfile.TemporaryDirectory() as d:
            cfg = config.PADROES | {"nota_minima": -99, "perfil": {**PERFIL, "habilidades": {"carta": 3}},
                                    "alerta": {**config.PADROES["alerta"], "ativo": False}}
            args = mock.Mock(arquivo=None, paginas=None, sem_ia=True, sem_alerta=True)
            with mock.patch.object(app, "coletar", return_value=ps), \
                    mock.patch.object(app, "_ids_a_ignorar", return_value={alvo}):
                app.rodar(cfg, args, Path(d), threading.Event())
            doc = (Path(d) / "relatorio.html").read_text(encoding="utf-8")
        self.assertNotIn(alvo, doc)
        self.assertIn("803622", doc)

    def test_rodada_sobre_html_real_gera_relatorio_e_nao_grava_historico_com_arquivo(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = config.PADROES | {"nota_minima": 1, "perfil": {**PERFIL, "habilidades": {"marketing": 3}}}
            args = mock.Mock(arquivo=str(FIXTURE), paginas=None, sem_ia=True, sem_alerta=True)
            app.rodar(cfg, args, Path(d), threading.Event())
            self.assertTrue((Path(d) / "relatorio.html").exists())
            db = banco.abrir(Path(d) / "vistos.db")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM vistos").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
