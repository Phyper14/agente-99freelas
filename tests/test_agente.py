import io
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from agente99 import app, banco, codex, config, gemini, ia, relatorio, sessao, telegram
from agente99.parser import extrair_projetos
from agente99.pontuacao import (achar_valores, aplicar_concorrencia, escopo_curto, limitar_ao_mercado,
                                 limites_do_mercado, penalidade_concorrencia, pontuar, sugerir_orcamento)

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


class Concorrencia(unittest.TestCase):
    def test_faixas_de_desconto(self):
        casos = {None: 0, 0: 0, 49: 0, 50: 1, 99: 1, 100: 2, 199: 2, 200: 3, 500: 3}
        for propostas, esperado in casos.items():
            self.assertEqual(penalidade_concorrencia(propostas), esperado, propostas)

    def test_nota_final_desconta_e_nunca_fica_negativa(self):
        self.assertEqual(aplicar_concorrencia({"nota": 9}, 250), {"nota": 9, "penalidade": 3, "nota_final": 6})
        self.assertEqual(aplicar_concorrencia({"nota": 2}, 250)["nota_final"], 0)
        self.assertEqual(aplicar_concorrencia({"nota": 9}, 3)["nota_final"], 9)

    def test_valor_alto_reduz_um_nivel_da_penalidade(self):
        av = aplicar_concorrencia({"nota": 8, "valor": 1000}, 120, valor_alto=1000)  # 120 propostas: -2 -> -1
        self.assertEqual((av["penalidade"], av["nota_final"]), (1, 7))
        self.assertEqual(aplicar_concorrencia({"nota": 8, "valor": 999}, 120, valor_alto=1000)["penalidade"], 2)
        self.assertEqual(aplicar_concorrencia({"nota": 8, "valor": 5000}, 60, valor_alto=1000)["penalidade"], 0)
        self.assertEqual(aplicar_concorrencia({"nota": 8, "valor": 5000}, 3, valor_alto=1000)["penalidade"], 0)  # nunca negativa

    def test_alivio_desligado_ou_sem_valor_mantem_a_penalidade(self):
        self.assertEqual(aplicar_concorrencia({"nota": 8, "valor": 5000}, 120, valor_alto=0)["penalidade"], 2)
        self.assertEqual(aplicar_concorrencia({"nota": 8, "valor": None}, 120, valor_alto=1000)["penalidade"], 2)
        self.assertEqual(aplicar_concorrencia({"nota": 8}, 120)["penalidade"], 2)  # padrão: sem alívio

    def test_alerta_usa_a_nota_descontada_e_nao_a_bruta(self):
        cfg = Alerta.CFG
        disputado = projeto(pontos=1, avaliacao={"nota": 9, "nota_final": 6, "penalidade": 3})
        livre = projeto(pontos=1, avaliacao={"nota": 7, "nota_final": 7, "penalidade": 0})
        self.assertFalse(app.merece_alerta(disputado, cfg, time.time()))
        self.assertTrue(app.merece_alerta(livre, cfg, time.time()))

    def test_ordem_usa_a_nota_descontada(self):
        a = projeto(id="a", pontos=1, avaliacao={"nota_final": 6})  # 9 bruto, 176 propostas
        b = projeto(id="b", pontos=1, avaliacao={"nota_final": 7})
        c = projeto(id="c", pontos=50, avaliacao=None)  # sem IA vai para o fim
        self.assertEqual([p["id"] for p in sorted([a, c, b], key=app._chave_de_ordem, reverse=True)],
                         ["b", "a", "c"])

    def test_avaliar_do_app_aplica_o_desconto_pelas_propostas_do_projeto(self):
        cfg = config.PADROES | {"perfil": PERFIL}
        p = projeto(texto="x", meta={**projeto()["meta"], "propostas": 250})
        bruta = {"nota": 9, "nota_final": 9, "penalidade": 0, "resumo": "", "riscos": [],
                 "valor": None, "prazo_dias": None, "proposta": "ok"}
        with mock.patch.object(app.ia, "avaliar", return_value=bruta):
            app._avaliar(p, cfg, True)
        self.assertEqual((p["avaliacao"]["nota_final"], p["avaliacao"]["penalidade"]), (6, 3))

    def test_relatorio_e_telegram_mostram_o_desconto(self):
        ia_ = {"nota": 9, "nota_final": 6, "penalidade": 3, "resumo": "", "riscos": [], "prazo_dias": None}
        self.assertEqual(relatorio.nota_texto(ia_), "6/10 (9 - 3 de concorrência)")
        self.assertEqual(relatorio.nota_texto({**ia_, "nota_final": 9, "penalidade": 0}), "9/10")
        msg = telegram.montar_mensagem(projeto(pontos=1, orcamento=100, proposta="p", avaliacao=ia_))
        self.assertIn("6/10 (9 - 3 de concorrência)", msg)


class AvisosDaProposta(unittest.TestCase):
    def test_pega_superlativos_de_experiencia(self):
        for texto in ("Tenho total experiência com APIs", "forte experiência em Go", "Sou especialista em Python",
                      "ampla experiência", "Sou um EXPERT em dados", "Tenho experiência sólida em automações",
                      "tenho forte base em SQL", "domínio profundo de Go", "conhecimento amplo de redes",
                      "domínio sólido de APIs", "conhecimento vasto de dados"):
            self.assertTrue(ia.avisos_da_proposta(texto), texto)

    def test_nao_acusa_frase_normal(self):
        self.assertEqual(ia.avisos_da_proposta("Tenho experiência com Go e Python em projetos de API."), [])

    def test_aviso_entra_nos_riscos_da_avaliacao(self):
        d = {"nota": 7, "proposta": "Tenho total experiência nisso.", "riscos": ["escopo vago"]}
        r = ia.validar_avaliacao(d)
        self.assertEqual(r["riscos"], ["escopo vago", "Revisar: afirmação forte de experiência na proposta"])

    def test_sem_superlativo_nao_adiciona_risco(self):
        self.assertEqual(ia.validar_avaliacao({"nota": 7, "proposta": "Olá, posso ajudar.", "riscos": []})["riscos"], [])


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
               "palavras_busca": [""], "pausa_segundos": 1, "max_requisicoes": 40}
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


class Resposta:
    def __init__(self, dados):
        self._dados = dados

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps(self._dados).encode()


AVALIACAO_OK = {"nota": 8, "resumo": "r", "riscos": [], "valor": 300, "prazo_dias": 3, "proposta": "Olá"}
RESPOSTA_IA = {"content": [{"type": "text", "text": json.dumps(AVALIACAO_OK)}]}
ENV_WIF = {"ANTHROPIC_FEDERATION_RULE_ID": "fdrl_x", "ANTHROPIC_ORGANIZATION_ID": "org-1",
           "ANTHROPIC_SERVICE_ACCOUNT_ID": "svac_x", "ANTHROPIC_WORKSPACE_ID": "wrkspc_x",
           "ACTIONS_ID_TOKEN_REQUEST_URL": "https://gh.example/token?api-version=2",
           "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "req-tok"}


class FederacaoIA(unittest.TestCase):
    def setUp(self):
        ia.limpar_cache()
        self.addCleanup(ia.limpar_cache)

    def roteiro(self, jwt="JWT-1", expires_in=600):
        """urlopen falso: responde GitHub, troca de token e mensagem, e guarda as requisições."""
        self.reqs = []

        def falso(req, timeout=None):
            self.reqs.append(req)
            if req.full_url.startswith("https://gh.example"):
                return Resposta({"value": jwt})
            if req.full_url == ia.TOKEN_URL:
                return Resposta({"access_token": "sk-ant-oat01-ACESSO", "token_type": "Bearer",
                                 "expires_in": expires_in})
            return Resposta(RESPOSTA_IA)
        return falso

    def avaliar(self, env, falso):
        with mock.patch.dict(os.environ, env, clear=True), mock.patch("urllib.request.urlopen", falso):
            return ia.avaliar(projeto(), PERFIL, "m")

    def test_troca_o_jwt_e_chama_a_api_com_bearer(self):
        r = self.avaliar(ENV_WIF, self.roteiro())
        self.assertEqual(r["nota"], 8)
        github, troca, msg = self.reqs
        self.assertEqual(github.headers["Authorization"], "Bearer req-tok")
        self.assertIn("audience=https%3A%2F%2Fapi.anthropic.com", github.full_url)
        corpo = json.loads(troca.data)
        self.assertEqual(corpo["assertion"], "JWT-1")
        self.assertEqual(corpo["grant_type"], "urn:ietf:params:oauth:grant-type:jwt-bearer")
        self.assertEqual((corpo["federation_rule_id"], corpo["organization_id"]), ("fdrl_x", "org-1"))
        self.assertEqual((corpo["service_account_id"], corpo["workspace_id"]), ("svac_x", "wrkspc_x"))
        self.assertEqual(msg.headers["Authorization"], "Bearer sk-ant-oat01-ACESSO")
        self.assertNotIn("X-api-key", msg.headers)

    def test_chave_de_api_tem_prioridade_e_dispensa_a_troca(self):
        r = self.avaliar({**ENV_WIF, "ANTHROPIC_API_KEY": "k"}, self.roteiro())
        self.assertEqual(r["nota"], 8)
        self.assertEqual(len(self.reqs), 1)
        self.assertEqual(self.reqs[0].headers["X-api-key"], "k")

    def test_token_em_cache_nao_repete_a_troca(self):
        falso = self.roteiro()
        self.avaliar(ENV_WIF, falso)
        self.avaliar(ENV_WIF, falso)
        self.assertEqual(sum(r.full_url == ia.TOKEN_URL for r in self.reqs), 1)

    def test_token_vencido_pede_jwt_novo_e_troca_de_novo(self):
        falso = self.roteiro(expires_in=30)  # menor que a margem de renovação
        self.avaliar(ENV_WIF, falso)
        self.avaliar(ENV_WIF, falso)
        self.assertEqual(sum(r.full_url == ia.TOKEN_URL for r in self.reqs), 2)
        self.assertEqual(sum(r.full_url.startswith("https://gh.example") for r in self.reqs), 2)

    def test_troca_recusada_devolve_none_sem_chamar_a_api_nem_vazar_jwt(self):
        import urllib.error
        reqs = []

        def falso(req, timeout=None):
            reqs.append(req.full_url)
            if req.full_url.startswith("https://gh.example"):
                return Resposta({"value": "JWT-SECRETO"})
            raise urllib.error.HTTPError(req.full_url, 401, "Authentication failed", {}, None)

        with self.assertLogs("agente99.ia", "WARNING") as cap:
            r = self.avaliar(ENV_WIF, falso)
        self.assertIsNone(r)
        self.assertNotIn(ia.API, reqs)
        self.assertIn("HTTP 401", "\n".join(cap.output))
        self.assertNotIn("JWT-SECRETO", "\n".join(cap.output))

    def test_sem_variaveis_do_runner_nao_tenta_federacao(self):
        env = {k: v for k, v in ENV_WIF.items() if not k.startswith("ACTIONS_")}
        with mock.patch("urllib.request.urlopen") as u, mock.patch.dict(os.environ, env, clear=True), \
                self.assertNoLogs("agente99.ia", "WARNING"):
            self.assertIsNone(ia.avaliar(projeto(), PERFIL, "m"))
            u.assert_not_called()

    def test_sem_regra_ou_organizacao_nao_tenta_federacao(self):
        for faltando in ("ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_ORGANIZATION_ID"):
            env = {k: v for k, v in ENV_WIF.items() if k != faltando}
            with mock.patch("urllib.request.urlopen") as u, mock.patch.dict(os.environ, env, clear=True):
                self.assertIsNone(ia.avaliar(projeto(), PERFIL, "m"))
                u.assert_not_called()

    def test_ids_opcionais_vazios_ficam_fora_do_corpo(self):
        env = {**ENV_WIF, "ANTHROPIC_SERVICE_ACCOUNT_ID": "", "ANTHROPIC_WORKSPACE_ID": ""}
        self.avaliar(env, self.roteiro())
        corpo = json.loads(self.reqs[1].data)
        self.assertNotIn("service_account_id", corpo)
        self.assertNotIn("workspace_id", corpo)


RESPOSTA_GEMINI = {"candidates": [{"content": {"parts": [{"text": json.dumps(AVALIACAO_OK)}]}}]}


class ProvedorGemini(unittest.TestCase):
    def setUp(self):
        ia.limpar_cache()
        self.addCleanup(ia.limpar_cache)
        self.esperas = []
        p = mock.patch.object(gemini, "_dormir", self.esperas.append)
        p.start()
        self.addCleanup(p.stop)

    def avaliar(self, falso, env=None, provedor="gemini"):
        env = {"GEMINI_API_KEY": "chave-gemini"} if env is None else env
        with mock.patch.dict(os.environ, env, clear=True), mock.patch("urllib.request.urlopen", falso):
            return ia.avaliar(projeto(), PERFIL, "gemini-x", provedor=provedor)

    def test_monta_a_requisicao_e_le_a_resposta(self):
        reqs = []

        def falso(req, timeout=None):
            reqs.append(req)
            return Resposta(RESPOSTA_GEMINI)

        self.assertEqual(self.avaliar(falso)["nota"], 8)
        req = reqs[0]
        self.assertEqual(req.full_url, "https://generativelanguage.googleapis.com/v1beta/models/gemini-x:generateContent")
        self.assertEqual(req.headers["X-goog-api-key"], "chave-gemini")
        self.assertNotIn("chave-gemini", req.full_url)  # chave só no cabeçalho
        corpo = json.loads(req.data)
        self.assertEqual(corpo["generationConfig"]["responseMimeType"], "application/json")
        self.assertIn("<projeto>", corpo["contents"][0]["parts"][0]["text"])

    def test_prompt_leva_propostas_regua_e_restricao_de_tecnologias(self):
        reqs = []

        def falso(req, timeout=None):
            reqs.append(json.loads(req.data)["contents"][0]["parts"][0]["text"])
            return Resposta(RESPOSTA_GEMINI)

        pr = projeto(meta={**projeto()["meta"], "propostas": 176})
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}, clear=True), \
                mock.patch("urllib.request.urlopen", falso):
            ia.avaliar(pr, PERFIL, "m", provedor="gemini")
        prompt = reqs[0]
        self.assertIn("Propostas já enviadas: 176", prompt)
        self.assertIn("Habilidades: python, r", prompt)
        self.assertIn("pelo ENCAIXE com o perfil", prompt)
        self.assertNotIn("menos de 1 em cada 10", prompt)  # a régua estrita comprimia tudo em 5-7
        self.assertIn("Média das propostas indisponível", prompt)  # sem média, a IA estima pelo escopo
        self.assertIn("SOMENTE tecnologias da lista de habilidades", prompt)
        # o desconto por concorrência é feito uma vez só, no código: o modelo não pode descontar também
        self.assertIn("NÃO considere o número de propostas", prompt)

    def test_ignora_partes_de_raciocinio(self):
        dados = {"candidates": [{"content": {"parts": [{"text": "pensando...", "thought": True},
                                                          {"text": json.dumps(AVALIACAO_OK)}]}}]}
        self.assertEqual(self.avaliar(lambda r, timeout=None: Resposta(dados))["nota"], 8)

    def test_extrair_descarta_o_raciocinio_e_junta_so_a_resposta(self):
        dados = {"candidates": [{"content": {"parts": [{"text": "pensando", "thought": True},
                                                          {"text": "A"}, {"text": "B"}]}}]}
        self.assertEqual(gemini._extrair(dados), "AB")

    def test_resposta_sem_candidatos_nem_feedback_diz_nenhum(self):
        with self.assertLogs("agente99.gemini", "WARNING") as cap:
            self.assertIsNone(gemini._extrair({}))
        self.assertIn("bloqueio: nenhum", "\n".join(cap.output))

    def test_sem_chave_nao_chama_a_rede(self):
        with mock.patch("urllib.request.urlopen") as u:
            self.assertIsNone(self.avaliar(u, env={}))
            u.assert_not_called()

    def test_espaca_as_chamadas_para_respeitar_15_por_minuto(self):
        falso = lambda r, timeout=None: Resposta(RESPOSTA_GEMINI)
        self.avaliar(falso)
        self.avaliar(falso)
        self.assertEqual(len(self.esperas), 1)  # a primeira não espera; a segunda sim
        self.assertTrue(0 < self.esperas[0] <= gemini.INTERVALO_S)

    def test_429_espera_e_tenta_de_novo(self):
        import urllib.error
        chamadas = []

        def falso(req, timeout=None):
            chamadas.append(1)
            if len(chamadas) == 1:
                raise urllib.error.HTTPError(req.full_url, 429, "limite", {}, None)
            return Resposta(RESPOSTA_GEMINI)

        self.assertEqual(self.avaliar(falso)["nota"], 8)
        self.assertEqual(len(chamadas), 2)
        self.assertIn(gemini.ESPERA_429_S, self.esperas)

    def test_cota_esgotada_para_de_chamar_ate_o_fim_da_rodada(self):
        import urllib.error
        chamadas = []

        def falso(req, timeout=None):
            chamadas.append(1)
            raise urllib.error.HTTPError(req.full_url, 429, "cota", {}, None)

        with self.assertLogs("agente99.gemini", "ERROR"):
            self.assertIsNone(self.avaliar(falso))
        self.assertEqual(len(chamadas), gemini.TENTATIVAS)
        self.assertIsNone(self.avaliar(falso))  # rodada seguinte do mesmo processo
        self.assertEqual(len(chamadas), gemini.TENTATIVAS)  # nenhuma chamada nova

    def test_erro_temporario_espera_e_tenta_de_novo(self):
        import urllib.error
        chamadas = []

        def falso(req, timeout=None):
            chamadas.append(1)
            if len(chamadas) < 3:
                raise urllib.error.HTTPError(req.full_url, 503, "sobrecarga", {}, None)
            return Resposta(RESPOSTA_GEMINI)

        with self.assertLogs("agente99.gemini", "WARNING"):
            self.assertEqual(self.avaliar(falso)["nota"], 8)
        self.assertEqual(len(chamadas), 3)
        self.assertIn(gemini.ESPERA_5XX_S, self.esperas)
        self.assertIn(2 * gemini.ESPERA_5XX_S, self.esperas)  # a espera cresce

    def test_erro_temporario_persistente_devolve_none_sem_desligar_a_ia(self):
        import urllib.error
        chamadas = []

        def falso(req, timeout=None):
            chamadas.append(1)
            raise urllib.error.HTTPError(req.full_url, 503, "sobrecarga", {}, None)

        with self.assertLogs("agente99.gemini", "WARNING"):
            self.assertIsNone(self.avaliar(falso))
        self.assertEqual(len(chamadas), gemini.TENTATIVAS)
        with self.assertLogs("agente99.gemini", "WARNING"):
            self.avaliar(falso)
        self.assertEqual(len(chamadas), 2 * gemini.TENTATIVAS)  # só a cota (429) desliga a IA

    def test_erro_nao_429_nao_repete(self):
        import urllib.error
        chamadas = []

        def falso(req, timeout=None):
            chamadas.append(1)
            raise urllib.error.HTTPError(req.full_url, 400, "ruim", {}, None)

        with self.assertLogs("agente99.gemini", "WARNING"):
            self.assertIsNone(self.avaliar(falso))
        self.assertEqual(len(chamadas), 1)
        # um erro comum não pode desligar a IA pelo resto da rodada: só a cota esgotada (429) faz isso
        with self.assertLogs("agente99.gemini", "WARNING"):
            self.avaliar(falso)
        self.assertEqual(len(chamadas), 2)

    def test_resposta_bloqueada_devolve_none(self):
        dados = {"promptFeedback": {"blockReason": "SAFETY"}}
        with self.assertLogs("agente99.gemini", "WARNING") as cap:
            self.assertIsNone(self.avaliar(lambda r, timeout=None: Resposta(dados)))
        self.assertIn("SAFETY", "\n".join(cap.output))

    def test_chave_nunca_aparece_no_log(self):
        import urllib.error

        def falso(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 500, "x", {}, None)

        with self.assertLogs("agente99.gemini", "WARNING") as cap:
            self.avaliar(falso)
        self.assertNotIn("chave-gemini", "\n".join(cap.output))

    def test_provedor_gemini_nao_toca_na_anthropic_e_vice_versa(self):
        chamadas = []

        def falso(req, timeout=None):
            chamadas.append(req.full_url)
            return Resposta(RESPOSTA_GEMINI if "generativelanguage" in req.full_url else RESPOSTA_IA)

        env = {"GEMINI_API_KEY": "g", "ANTHROPIC_API_KEY": "a"}
        self.avaliar(falso, env=env, provedor="gemini")
        self.assertTrue(all("generativelanguage" in u for u in chamadas))
        chamadas.clear()
        self.avaliar(falso, env=env, provedor="anthropic")
        self.assertTrue(all("anthropic.com" in u for u in chamadas))

    def test_app_repassa_o_provedor_da_config(self):
        cfg = config.PADROES | {"perfil": PERFIL, "ia": {"ativa": True, "provedor": "gemini", "modelo": "m",
                                                           "max_avaliacoes": 1}}
        with mock.patch.object(app.ia, "avaliar", return_value=None) as av:
            app._avaliar(projeto(texto="x"), cfg, True)
        self.assertEqual(av.call_args.kwargs["provedor"], "gemini")


class ProvedorConfig(unittest.TestCase):
    def base(self, **ia_):
        return {**config.PADROES, "url_listagem": "https://s/projects?q={termo}&page={pagina}",
                "perfil": dict(PERFIL), "ia": {**config.PADROES["ia"], **ia_}}

    def test_padrao_continua_anthropic(self):
        self.assertEqual(config.PADROES["ia"]["provedor"], "anthropic")

    def test_provedor_desconhecido_e_rejeitado(self):
        with self.assertRaises(config.ConfigError):
            config.validar(self.base(provedor="openai"))

    def test_gemini_e_aceito(self):
        config.validar(self.base(provedor="gemini", modelo="gemini-3.5-flash-lite"))

    def test_modelo_vazio_e_rejeitado(self):
        with self.assertRaises(config.ConfigError):
            config.validar(self.base(modelo=" "))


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
        p = projeto(pontos=99, avaliacao={"nota": 5, "nota_final": 5, "penalidade": 0})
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
    IA = {"nota": 9, "nota_final": 6, "penalidade": 3, "resumo": "resumo-x", "riscos": ["Revisar: x", "outro"],
          "prazo_dias": 5}

    def _gerar(self, itens, agora=1_000_000_000):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "r.html"
            relatorio.gerar(itens, f, agora)
            return f.read_text(encoding="utf-8")

    def _p(self, **extra):
        base = dict(titulo="T", pontos=2, motivos=[], orcamento=1200, proposta="p", avaliacao=self.IA)
        return projeto(**{**base, **extra})

    def test_modelo_de_proposta_preserva_virgulas_e_formata_o_valor_em_reais(self):
        perfil = {**PERFIL, "apresentacao": "Faço A, B e C; cartão, PIX e mais."}
        txt = relatorio.proposta_modelo({"titulo": "Projeto, grande"}, perfil, 12345)
        self.assertIn("Faço A, B e C; cartão, PIX e mais.", txt)  # vírgulas do perfil intactas
        self.assertIn("com qualidade, eu faria", txt)  # e as do texto fixo
        self.assertIn("Valor: R$ 12.345.", txt)  # só o número troca vírgula por ponto

    def test_card_mostra_nota_final_desconto_e_avisos_de_revisao(self):
        doc = self._gerar([self._p()])
        self.assertIn("Nota 6 de 10", doc)
        self.assertIn("Nota da IA 9 − 3 de concorrência", doc)
        self.assertIn("Revisar: x", doc)
        self.assertIn("outro", doc)

    def test_sem_desconto_nao_mostra_a_linha_de_concorrencia(self):
        doc = self._gerar([self._p(avaliacao={**self.IA, "nota": 6, "penalidade": 0})])
        self.assertNotIn("de concorrência", doc)

    def test_orcamento_em_reais_com_separador_de_milhar_e_prazo(self):
        doc = self._gerar([self._p()])
        self.assertIn("R$ 1.200", doc)
        self.assertIn("5 dias", doc)

    def test_sem_ia_mostra_pontos_e_nao_inventa_nota(self):
        doc = self._gerar([self._p(avaliacao=None, pontos=18)])
        self.assertIn("<strong>18</strong><small>pts</small>", doc)
        self.assertNotIn("de 10", doc)

    def test_faixas_de_cor_acompanham_a_nota(self):
        for nota, faixa in ((7, "forte"), (6, "media"), (5, "media"), (4, "baixa"), (0, "baixa")):
            doc = self._gerar([self._p(avaliacao={**self.IA, "nota_final": nota})])
            self.assertIn(f'class="nota nota-{faixa}"', doc, nota)  # o elemento, não o CSS

    def test_alertado_ganha_icone_e_estilo_proprio_alem_da_cor(self):
        ok = self._gerar([self._p(situacao="alerta enviado", alertado=True)])
        nao = self._gerar([self._p(situacao="sem alerta: nota 5", alertado=False)])
        self.assertIn('<li class="chip ok">', ok)
        self.assertNotIn('<li class="chip ok">', nao)
        self.assertIn("alerta enviado", ok)  # o significado está no texto, não só na cor

    def test_resumo_do_topo_conta_projetos_alertados_e_melhor_nota(self):
        doc = self._gerar([self._p(alertado=True), self._p(alertado=False, avaliacao={**self.IA, "nota_final": 3})])
        self.assertIn("<dt>Projetos</dt><dd>2</dd>", doc)
        self.assertIn("<dt>Alertados</dt><dd>1</dd>", doc)
        self.assertIn("<dt>Melhor nota</dt><dd>6/10</dd>", doc)

    def test_data_de_geracao_em_horario_de_brasilia(self):
        # 1_000_000_000 = 2001-09-09 01:46:40 UTC -> 08/09 22:46 em UTC-3
        self.assertIn("Gerado em 08/09 às 22:46", self._gerar([self._p()]))

    def test_pagina_adequada_ao_celular_e_acessivel(self):
        doc = self._gerar([self._p()])
        for esperado in ('name="viewport"', 'lang="pt-BR"', "prefers-color-scheme:dark", "prefers-reduced-motion",
                         ":focus-visible", 'aria-label="Texto da proposta"', 'role="status"', "min-height:44px"):
            self.assertIn(esperado, doc)

    def test_relatorio_vazio_explica_em_vez_de_ficar_em_branco(self):
        self.assertIn("Nenhum projeto novo", self._gerar([]))

    def test_nenhum_recurso_externo(self):
        doc = self._gerar([self._p()])
        for carrega_rede in ("<link", "@import", "url(", "src=", "<iframe", "<img"):
            self.assertNotIn(carrega_rede, doc)  # só links de navegação; nada é baixado ao abrir

    def test_escapa_conteudo_do_projeto(self):
        p = projeto(titulo="<img src=x onerror=1>", pontos=1, motivos=["<b>m</b>"], orcamento=100,
                    proposta="</textarea><script>alert(1)</script>", avaliacao=None,
                    descricao="<svg onload=1>", situacao="<i>s</i>")
        doc = self._gerar([p])
        for cru in ("<img src=x", "</textarea><script>", "<svg onload", "<b>m</b>", "<i>s</i>"):
            self.assertNotIn(cru, doc)
        self.assertEqual(doc.count("<script>"), 1)  # só o script do próprio relatório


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


class ResumoDasNotas(unittest.TestCase):
    def test_conta_por_nota_final_da_maior_para_a_menor(self):
        ps = [{"avaliacao": {"nota_final": n}} for n in (5, 6, 5, 0, 5)]
        self.assertEqual(app.resumo_das_notas(ps), "6×1, 5×3, 0×1")

    def test_ignora_projetos_sem_avaliacao_e_fica_vazio_sem_ia(self):
        self.assertEqual(app.resumo_das_notas([{"avaliacao": None}, {"avaliacao": {"nota_final": 4}}]), "4×1")
        self.assertEqual(app.resumo_das_notas([{"avaliacao": None}]), "")

    def test_log_da_rodada_traz_as_notas_sem_titulos(self):
        ps = {p["id"]: p for p in extrair_projetos(FIXTURE.read_text(encoding="utf-8"))}
        cfg = config.PADROES | {"nota_minima": -99, "perfil": {**PERFIL, "habilidades": {"carta": 3}},
                                "alerta": {**config.PADROES["alerta"], "conta_premium": True, "ativo": False}}
        args = mock.Mock(arquivo=None, paginas=None, sem_ia=False, sem_alerta=True)

        def avaliar(p, c, u):
            p["avaliacao"] = {"nota_final": 6, "nota": 6, "penalidade": 0, "valor": 0, "proposta": "x",
                              "resumo": "", "riscos": [], "prazo_dias": 5}
            p["proposta"], p["orcamento"] = "x", 300
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}, clear=True), \
                mock.patch.object(app, "coletar", return_value=ps), \
                mock.patch.object(app, "_ids_a_ignorar", return_value=set()), \
                mock.patch.object(app, "_avaliar", side_effect=avaliar), \
                self.assertLogs("agente99", "INFO") as cap:
            app.rodar(cfg, args, Path(d), threading.Event())
        saida = "\n".join(cap.output)
        self.assertRegex(saida, r"notas finais da IA: 6×\d+")
        self.assertNotIn("Redação", saida)


class SituacaoDoAlerta(unittest.TestCase):
    AGORA = 1_000_000_000
    CFG = {"alerta": {**config.PADROES["alerta"], "nota_ia_minima": 6, "pontos_minimos": 8, "idade_max_horas": 72}}

    def _pr(self, horas=5, nota=None, pontos=3, id="1"):
        av = ({"nota": nota, "nota_final": nota, "penalidade": 0, "resumo": "", "riscos": [], "prazo_dias": None}
              if nota is not None else None)
        return {"id": id, "avaliacao": av, "pontos": pontos, "publicado_em": self.AGORA - horas * 3600}

    def _s(self, pr, enviados=()):
        return app.situacao_do_alerta(pr, self.CFG, self.AGORA, set(enviados))

    def test_alertado(self):
        self.assertEqual(self._s(self._pr(nota=7), {"1"}), "publicado há 5 h · alerta enviado")

    def test_antigo_demais(self):
        self.assertEqual(self._s(self._pr(horas=130, nota=9)), "publicado há 130 h · sem alerta: mais de 72 h")

    def test_nota_abaixo_do_minimo(self):
        self.assertEqual(self._s(self._pr(nota=5)), "publicado há 5 h · sem alerta: nota 5 < 6")

    def test_sem_ia_usa_pontos(self):
        self.assertIn("sem alerta: 3 pts < 8", self._s(self._pr(nota=None, pontos=3)))

    def test_bom_mas_nao_enviado_nao_afirma_motivo_falso(self):
        self.assertIn("não enviado", self._s(self._pr(nota=8)))

    def test_sem_data_nao_inventa_idade(self):
        pr = self._pr(nota=5); pr["publicado_em"] = None
        self.assertEqual(self._s(pr), "sem alerta: nota 5 < 6")

    def test_card_mostra_a_situacao(self):
        pr = {**self._pr(nota=5), "situacao": "publicado há 5 h · sem alerta: nota 5 < 6", "titulo": "t", "url": "u",
              "motivos": [], "meta": {"propostas": 1}, "descricao": "", "orcamento": 300, "proposta": "p"}
        self.assertIn("sem alerta: nota 5 &lt; 6", relatorio._card(pr))


class EnviarArquivo(unittest.TestCase):
    ENV = {"TELEGRAM_BOT_TOKEN": "123456:SEGREDO", "TELEGRAM_CHAT_ID": "42"}

    def _enviar(self, erro=None):
        capturado = {}

        def falso(req, timeout):
            capturado["req"] = req
            if erro:
                raise erro
            return io.BytesIO(b'{"ok": true}')
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, self.ENV, clear=True), \
                mock.patch("urllib.request.urlopen", side_effect=falso):
            f = Path(d) / "relatorio.html"
            f.write_text("<html>CONTEUDO-DO-RELATORIO</html>", encoding="utf-8")
            ok = telegram.enviar_arquivo(f, "legenda teste")
        return ok, capturado.get("req")

    def test_envia_multipart_com_o_arquivo_e_o_chat(self):
        ok, req = self._enviar()
        self.assertTrue(ok)
        self.assertTrue(req.full_url.endswith("/sendDocument"))
        self.assertTrue(req.get_header("Content-type").startswith("multipart/form-data; boundary="))
        corpo = req.data.decode()
        for esperado in ('name="chat_id"\r\n\r\n42', "legenda teste", 'filename="relatorio.html"', "CONTEUDO-DO-RELATORIO"):
            self.assertIn(esperado, corpo)

    def test_sem_credenciais_nao_chama_a_rede(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("urllib.request.urlopen") as u:
            self.assertFalse(telegram.enviar_arquivo("x.html", "l"))
            u.assert_not_called()

    def test_recusa_devolve_false_e_o_token_nao_vai_para_o_log(self):
        erro = urllib.error.HTTPError("https://api.telegram.org/bot123456:SEGREDO/sendDocument", 400, "x", {}, None)
        with self.assertLogs("agente99.telegram", "ERROR") as cap:
            ok, _ = self._enviar(erro=erro)
        self.assertFalse(ok)
        self.assertIn("HTTP 400", "\n".join(cap.output))
        self.assertNotIn("SEGREDO", "\n".join(cap.output))


class EnviarResumo(unittest.TestCase):
    AGORA = 1_000_000_000

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.db = banco.abrir(self.base / "v.db")
        self.addCleanup(self.db.close)
        self.cfg = config.PADROES
        self.args = mock.Mock(arquivo=None, sem_alerta=False, enviar_relatorio=False)
        banco.guardar_para_resumo(self.db, [self._item("a", 9)], self.AGORA - 60)

    def _item(self, pid, nota):
        return projeto(id=pid, titulo=pid, url=f"https://x/{pid}", publicado_em=self.AGORA - 60, pontos=5,
                       orcamento=300, proposta="", motivos=[], situacao="sem alerta", alertado=False,
                       avaliacao={"nota": nota, "nota_final": nota, "penalidade": 0, "prazo_dias": 5,
                                  "resumo": "r", "riscos": [], "valor": 300, "proposta": "t"})

    def _rodar(self, agora=None, args=None, cfg=None, configurado=True):
        enviados = []
        with mock.patch.object(telegram, "configurado", return_value=configurado), \
                mock.patch.object(telegram, "enviar_arquivo",
                                  side_effect=lambda c, l: enviados.append(Path(c).read_text(encoding="utf-8")) or True):
            app._enviar_resumo(self.db, cfg or self.cfg, args or self.args, self.base, agora or self.AGORA)
        return enviados

    def test_envia_a_cada_seis_horas(self):
        self.assertEqual(len(self._rodar()), 1)
        self.assertEqual(self._rodar(self.AGORA + 5 * 3600), [])
        banco.guardar_para_resumo(self.db, [self._item("b", 8)], self.AGORA + 5 * 3600)
        self.assertEqual(len(self._rodar(self.AGORA + 6 * 3600)), 1)

    def test_resumo_traz_so_o_que_ficou_na_janela_e_todas_as_rodadas(self):
        banco.guardar_para_resumo(self.db, [self._item("velho", 9)], self.AGORA - 7 * 3600)
        banco.guardar_para_resumo(self.db, [self._item("b", 8)], self.AGORA - 30)
        doc = self._rodar()[0]
        self.assertIn("https://x/a", doc)
        self.assertIn("https://x/b", doc)  # rodadas diferentes entram no mesmo resumo
        self.assertNotIn("https://x/velho", doc)  # fora das 6 h

    def test_projeto_reavaliado_aparece_uma_vez_com_a_ultima_avaliacao(self):
        banco.guardar_para_resumo(self.db, [self._item("a", 2)], self.AGORA - 30)
        doc = self._rodar()[0]
        self.assertEqual(doc.count("<article"), 1)  # um card só, não um por rodada
        itens = banco.itens_do_resumo(self.db, self.AGORA - 3600)
        self.assertEqual([(p["id"], p["avaliacao"]["nota"]) for p in itens], [("a", 2)])

    def test_ordena_pela_nota_da_ia(self):
        banco.guardar_para_resumo(self.db, [self._item("b", 10)], self.AGORA - 30)  # guardado depois, nota maior
        doc = self._rodar()[0]
        self.assertLess(doc.index("https://x/b"), doc.index("https://x/a"))

    def test_item_exatamente_no_inicio_da_janela_entra(self):
        banco.guardar_para_resumo(self.db, [self._item("borda", 8)], self.AGORA - 6 * 3600)
        self.assertIn("https://x/borda", self._rodar()[0])

    def test_janela_vazia_nao_envia_nem_gasta_o_aviso(self):
        self.assertEqual(self._rodar(self.AGORA + 10 * 3600), [])
        banco.guardar_para_resumo(self.db, [self._item("c", 8)], self.AGORA + 10 * 3600)
        self.assertEqual(len(self._rodar(self.AGORA + 10 * 3600)), 1)  # o vazio não consumiu a janela

    def test_pedido_explicito_envia_mesmo_dentro_da_janela(self):
        self._rodar()
        self.args.enviar_relatorio = True
        self.assertEqual(len(self._rodar()), 1)

    def test_pode_ser_desligado(self):
        cfg = {**self.cfg, "alerta": {**self.cfg["alerta"], "relatorio_diario": False}}
        self.assertEqual(self._rodar(cfg=cfg), [])

    def test_intervalo_vem_da_config(self):
        cfg = {**self.cfg, "alerta": {**self.cfg["alerta"], "relatorio_horas": 1}}
        self.assertEqual(len(self._rodar(cfg=cfg)), 1)
        banco.guardar_para_resumo(self.db, [self._item("b", 8)], self.AGORA + 3700)
        self.assertEqual(len(self._rodar(self.AGORA + 3700, cfg=cfg)), 1)

    def test_nao_envia_sem_telegram_sem_alerta_ou_com_arquivo(self):
        self.assertEqual(self._rodar(configurado=False), [])
        self.args.sem_alerta = True
        self.assertEqual(self._rodar(), [])
        self.args.sem_alerta, self.args.arquivo = False, "pagina.html"
        self.assertEqual(self._rodar(), [])

    def test_config_rejeita_intervalo_invalido(self):
        ok = {**config.PADROES, "perfil": PERFIL, "url_listagem": "https://s/projects?q={termo}&page={pagina}"}
        config.validar(ok)  # o cenário base é válido: só o intervalo faz os casos abaixo falharem
        for ruim in (0, -1, True, "6"):
            cfg = {**ok, "alerta": {**config.PADROES["alerta"], "relatorio_horas": ruim}}
            with self.assertRaises(config.ConfigError, msg=repr(ruim)):
                config.validar(cfg)


class RodadaComRelatorio(unittest.TestCase):
    def test_relatorio_enviado_ja_traz_a_situacao_de_cada_projeto(self):
        ps = {p["id"]: p for p in extrair_projetos(FIXTURE.read_text(encoding="utf-8"))}
        cfg = config.PADROES | {"nota_minima": -99, "perfil": {**PERFIL, "habilidades": {"carta": 3}}}
        args = mock.Mock(arquivo=None, paginas=None, sem_ia=True, sem_alerta=False, enviar_relatorio=False)
        enviado = {}

        def captura(caminho, legenda):
            enviado["doc"] = Path(caminho).read_text(encoding="utf-8")
            return True
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(app, "coletar", return_value=ps), \
                mock.patch.object(app, "_ids_a_ignorar", return_value=set()), \
                mock.patch.object(telegram, "configurado", return_value=True), \
                mock.patch.object(telegram, "enviar", return_value=False), \
                mock.patch.object(telegram, "enviar_arquivo", side_effect=captura):
            app.rodar(cfg, args, Path(d), threading.Event())
        self.assertIn("sem alerta:", enviado["doc"])

    def test_projeto_alertado_aparece_como_alerta_enviado(self):
        ps = {p["id"]: p for p in extrair_projetos(FIXTURE.read_text(encoding="utf-8"))}
        cfg = config.PADROES | {"nota_minima": -99, "perfil": {**PERFIL, "habilidades": {"carta": 3}},
                                "alerta": {**config.PADROES["alerta"], "conta_premium": True, "pontos_minimos": -99,
                                           "idade_max_horas": 10**9, "relatorio_diario": False}}
        args = mock.Mock(arquivo=None, paginas=None, sem_ia=True, sem_alerta=False, enviar_relatorio=True)
        enviado = {}
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(app, "coletar", return_value=ps), \
                mock.patch.object(app, "_ids_a_ignorar", return_value=set()), \
                mock.patch.object(telegram, "configurado", return_value=True), \
                mock.patch.object(telegram, "enviar", return_value=True), \
                mock.patch.object(telegram, "enviar_arquivo",
                                  side_effect=lambda c, l: enviado.update(doc=Path(c).read_text(encoding="utf-8")) or True):
            app.rodar(cfg, args, Path(d), threading.Event())
        self.assertIn("alerta enviado", enviado["doc"])
        self.assertIn('class="chip ok"', enviado["doc"])  # o relatório recebe a marca de alertado

    def _rodar_com_ia(self, avaliacao, db_dir, relatorios):
        ps = {p["id"]: p for p in extrair_projetos(FIXTURE.read_text(encoding="utf-8"))}
        cfg = config.PADROES | {"nota_minima": -99, "perfil": {**PERFIL, "habilidades": {"carta": 3}},
                                "ia": {**config.PADROES["ia"], "ativa": True},
                                "alerta": {**config.PADROES["alerta"], "conta_premium": True, "pontos_minimos": -99,
                                           "idade_max_horas": 10**9}}
        args = mock.Mock(arquivo=None, paginas=None, sem_ia=False, sem_alerta=False, enviar_relatorio=True)
        enviados = []
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(app, "coletar", return_value=ps), \
                mock.patch.object(app, "_ids_a_ignorar", return_value=set()), \
                mock.patch.object(app.ia, "avaliar", return_value=avaliacao), \
                mock.patch.object(telegram, "configurado", return_value=True), \
                mock.patch.object(telegram, "enviar", side_effect=lambda p: enviados.append(p) or True), \
                mock.patch.object(telegram, "enviar_arquivo",
                                  side_effect=lambda c, l: relatorios.append(Path(c).read_text(encoding="utf-8")) or True):
            app.rodar(cfg, args, Path(db_dir), threading.Event())
        return ps, enviados

    def test_ia_que_falha_nao_alerta_nao_marca_visto_e_aparece_no_relatorio(self):
        relatorios = []
        with tempfile.TemporaryDirectory() as d:
            ps, enviados = self._rodar_com_ia(None, d, relatorios)
            self.assertEqual(enviados, [])  # sem nota, nem com pontos de sobra
            db = banco.abrir(Path(d) / "vistos.db")
            try:
                self.assertTrue(all(banco.ja_visto(db, i) is False for i in ps))
            finally:
                db.close()
        self.assertIn("IA indisponível", relatorios[0])  # o relatório mostra o projeto assim mesmo

    def test_ia_que_avalia_continua_alertando_e_marcando_visto(self):
        av = {"nota": 9, "nota_final": 9, "penalidade": 0, "prazo_dias": 5, "resumo": "ok",
              "riscos": [], "valor": 300, "proposta": "texto"}
        with tempfile.TemporaryDirectory() as d:
            ps, enviados = self._rodar_com_ia(av, d, [])
            self.assertEqual(len(enviados), config.PADROES["alerta"]["max_por_rodada"])
            db = banco.abrir(Path(d) / "vistos.db")
            try:
                self.assertTrue(all(banco.ja_visto(db, i) is True for i in ps))
            finally:
                db.close()


class TetoDeRequisicoes(unittest.TestCase):
    def cfg(self, teto, termos=("a", "b", "c")):
        return {"url_listagem": "https://www.99freelas.com.br/projects?q={termo}&page={pagina}",
                "palavras_busca": list(termos), "pausa_segundos": 0.01, "max_requisicoes": teto}

    def coletar(self, cfg, paginas):
        from agente99 import coleta
        urls = []

        def baixar(url, parar):
            urls.append(url)
            return FIXTURE.read_text(encoding="utf-8")
        with mock.patch.object(coleta, "baixar", side_effect=baixar):
            coleta.coletar(cfg, paginas, threading.Event())
        return urls

    def test_para_no_teto_e_avisa(self):
        with self.assertLogs("agente99", "WARNING") as cap:
            urls = self.coletar(self.cfg(3), 2)  # 3 termos x 2 páginas = 6 possíveis
        self.assertEqual(len(urls), 3)
        self.assertIn("teto de 3", "\n".join(cap.output))

    def test_abaixo_do_teto_baixa_tudo(self):
        urls = self.coletar(self.cfg(40), 2)
        self.assertEqual(len(urls), 6)

    EXTRA = "https://www.99freelas.com.br/projects?q={termo}&categoria=engenharia&page={pagina}"

    def test_coleta_tambem_as_listagens_extras_depois_da_principal(self):
        cfg = {**self.cfg(40, termos=("",)), "listagens_extras": [self.EXTRA]}
        urls = self.coletar(cfg, 2)
        self.assertEqual(len(urls), 4)  # 2 páginas da principal + 2 da extra
        self.assertTrue(all("categoria=engenharia" not in u for u in urls[:2]))
        self.assertTrue(all("categoria=engenharia" in u for u in urls[2:]))
        self.assertEqual(urls[3], self.EXTRA.format(termo="", pagina=2))

    def test_sem_extras_coleta_so_a_principal(self):
        self.assertEqual(len(self.coletar(self.cfg(40, termos=("",)), 2)), 2)

    def test_teto_vale_para_todas_as_listagens_juntas(self):
        cfg = {**self.cfg(3, termos=("",)), "listagens_extras": [self.EXTRA]}
        with self.assertLogs("agente99", "WARNING"):
            urls = self.coletar(cfg, 2)  # 4 possíveis, teto 3
        self.assertEqual(len(urls), 3)

    def test_config_valida_listagens_extras(self):
        base = {"nome": "N", "apresentacao": "A", "habilidades": {"go": 1}}

        def cfg(extras):
            return config.validar(config._mesclar(config.PADROES, {
                "perfil": base, "url_listagem": "https://x.com/?q={termo}&page={pagina}", "listagens_extras": extras}))
        self.assertEqual(cfg([])["listagens_extras"], [])
        self.assertEqual(cfg([self.EXTRA])["listagens_extras"], [self.EXTRA])
        for ruim in ("https://x.com/?q={termo}&page={pagina}", [self.EXTRA.replace("{pagina}", "1")],
                     [self.EXTRA.replace("{termo}", "")], [self.EXTRA.replace("https", "http")], [123]):
            with self.assertRaises(config.ConfigError, msg=ruim):
                cfg(ruim)
        with self.assertRaisesRegex(config.ConfigError, "lista de URLs"):  # string solta não vira lista de caracteres
            cfg(self.EXTRA)

    def test_config_valida_teto_e_valor_alto(self):
        base = {"nome": "N", "apresentacao": "A", "habilidades": {"go": 1}}
        cfg = lambda **kw: config.validar(config._mesclar(config.PADROES, {"perfil": base, "url_listagem": "https://x.com/?q={termo}&page={pagina}", **kw}))  # noqa: E731
        self.assertEqual(cfg()["max_requisicoes"], 40)
        for ruim in ({"max_requisicoes": 0}, {"max_requisicoes": "40"}, {"concorrencia": {"valor_alto": -1}},
                     {"concorrencia": {"valor_alto": True}}):
            with self.assertRaises(config.ConfigError, msg=ruim):
                cfg(**ruim)


class SemNota(unittest.TestCase):
    def test_arquivo_traz_texto_completo_link_e_perfil(self):
        pr = projeto(titulo="Projeto X", descricao="Descrição longa " * 50, pontos=7)
        txt = relatorio.sem_nota_md([pr], {**PERFIL, "apresentacao": "Backend em Go, com PIX."})
        self.assertIn("## Projeto X", txt)
        self.assertIn(pr["url"], txt)
        self.assertIn("Descrição longa " * 50, txt)  # texto inteiro, sem truncar
        self.assertIn("Backend em Go, com PIX.", txt)  # o perfil vai junto para a avaliação

    def test_avaliar_aplica_o_alivio_de_valor_alto_da_config(self):
        av = {"nota": 8, "valor": 5000, "prazo_dias": 5, "resumo": "", "riscos": [], "proposta": "t"}
        for valor_alto, esperado in ((1000, 1), (0, 2)):
            pr = projeto(pontos=5)
            pr["meta"] = {**pr["meta"], "propostas": 120}
            cfg = config.PADROES | {"perfil": PERFIL, "concorrencia": {"valor_alto": valor_alto}}
            with mock.patch.object(app.ia, "avaliar", return_value=dict(av)):
                app._avaliar(pr, cfg, True)
            self.assertEqual(pr["avaliacao"]["penalidade"], esperado, valor_alto)

    def _rodar(self, avaliacao, enviar_relatorio=False, sem_alerta=False):
        ps = {p["id"]: p for p in extrair_projetos(FIXTURE.read_text(encoding="utf-8"))}
        cfg = config.PADROES | {"nota_minima": -99, "perfil": {**PERFIL, "habilidades": {"carta": 3}},
                                "ia": {**config.PADROES["ia"], "ativa": True},
                                "alerta": {**config.PADROES["alerta"], "conta_premium": True, "relatorio_diario": False}}
        args = mock.Mock(arquivo=None, paginas=None, sem_ia=False, sem_alerta=sem_alerta,
                         enviar_relatorio=enviar_relatorio)
        arquivos = []
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(app, "coletar", return_value=ps), \
                mock.patch.object(app, "_ids_a_ignorar", return_value=set()), \
                mock.patch.object(app.ia, "avaliar", return_value=avaliacao), \
                mock.patch.object(telegram, "configurado", return_value=True), \
                mock.patch.object(telegram, "enviar", return_value=True), \
                mock.patch.object(telegram, "enviar_arquivo",
                                  side_effect=lambda c, l: arquivos.append((Path(c).name, Path(c).read_text(encoding="utf-8"))) or True):
            app.rodar(cfg, args, Path(d), threading.Event())
        return arquivos

    def test_ia_que_falha_envia_o_arquivo_com_os_projetos(self):
        nomes = [n for n, _ in self._rodar(None)]
        self.assertIn("sem-nota.md", nomes)

    def test_ia_que_avalia_nao_envia_arquivo(self):
        av = {"nota": 9, "nota_final": 9, "penalidade": 0, "prazo_dias": 5, "resumo": "ok",
              "riscos": [], "valor": 300, "proposta": "t"}
        self.assertNotIn("sem-nota.md", [n for n, _ in self._rodar(av)])

    def test_sem_alerta_nao_envia_nada(self):
        self.assertEqual(self._rodar(None, sem_alerta=True), [])

    def test_janela_de_6_horas_evita_repeticao(self):
        db = banco.abrir(Path(tempfile.mkdtemp()) / "v.db")
        try:
            args = mock.Mock(arquivo=None, sem_alerta=False, enviar_relatorio=False)
            cfg = config.PADROES | {"perfil": PERFIL}
            enviados = []
            falhos = [projeto(pontos=9)]
            with mock.patch.object(telegram, "configurado", return_value=True), \
                    mock.patch.object(telegram, "enviar_arquivo", side_effect=lambda c, l: enviados.append(1) or True), \
                    tempfile.TemporaryDirectory() as d:
                app._enviar_sem_nota(db, cfg, args, falhos, Path(d) / "sem-nota.md")
                app._enviar_sem_nota(db, cfg, args, falhos, Path(d) / "sem-nota.md")
                args.enviar_relatorio = True  # sob demanda ignora a janela
                app._enviar_sem_nota(db, cfg, args, falhos, Path(d) / "sem-nota.md")
            self.assertEqual(len(enviados), 2)
        finally:
            db.close()


class ProvedorCodex(unittest.TestCase):
    def setUp(self):
        codex.limpar()
        self.addCleanup(codex.limpar)
        p = mock.patch.object(codex.shutil, "which", return_value="/usr/bin/codex")
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def executor(resposta=None, codigo=0, capturas=None):
        def falso(cmd, **kw):
            if capturas is not None:
                capturas.append((cmd, kw))
            if resposta is not None:
                Path(cmd[cmd.index("-o") + 1]).write_text(resposta, encoding="utf-8")
            return mock.Mock(returncode=codigo, stdout="", stderr="")
        return falso

    def test_monta_o_comando_seguro_e_le_a_resposta(self):
        capturas = []
        with mock.patch.object(codex.subprocess, "run", self.executor("{\"nota\": 8}", capturas=capturas)):
            self.assertEqual(codex.texto("PROMPT SECRETO", "gpt-x"), "{\"nota\": 8}")
        cmd, kw = capturas[0]
        self.assertEqual(cmd[:2], ["codex", "exec"])
        for flag in ("--ephemeral", "--skip-git-repo-check"):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("-s") + 1], "read-only")  # sem escrita nem rede
        self.assertEqual(cmd[cmd.index("-m") + 1], "gpt-x")
        self.assertNotIn("PROMPT SECRETO", " ".join(cmd))  # prompt só pelo stdin
        self.assertEqual(kw["input"], "PROMPT SECRETO")
        self.assertEqual(kw["timeout"], codex.TIMEOUT_S)
        self.assertNotEqual(Path(kw["cwd"]).resolve(), Path.cwd().resolve())  # fora do repositório

    def test_sem_modelo_usa_o_padrao_do_codex(self):
        capturas = []
        with mock.patch.object(codex.subprocess, "run", self.executor("x", capturas=capturas)):
            codex.texto("p", "")
        self.assertNotIn("-m", capturas[0][0])

    def test_saida_diferente_de_zero_devolve_none_sem_vazar_o_prompt(self):
        with mock.patch.object(codex.subprocess, "run", self.executor(codigo=1)), \
                self.assertLogs("agente99.codex", "WARNING") as cap:
            self.assertIsNone(codex.texto("PROMPT SECRETO"))
        self.assertNotIn("PROMPT SECRETO", "\n".join(cap.output))
        self.assertIn("codex login status", "\n".join(cap.output))  # diz o que fazer

    def test_timeout_e_resposta_ausente_devolvem_none(self):
        import subprocess
        with mock.patch.object(codex.subprocess, "run", side_effect=subprocess.TimeoutExpired("codex", 1)), \
                self.assertLogs("agente99.codex", "WARNING"):
            self.assertIsNone(codex.texto("p"))
        with mock.patch.object(codex.subprocess, "run", self.executor(None)), \
                self.assertLogs("agente99.codex", "WARNING"):
            self.assertIsNone(codex.texto("p"))  # saiu 0 mas não escreveu o arquivo

    def test_sem_codex_no_path_desiste_pelo_resto_da_rodada(self):
        with mock.patch.object(codex.shutil, "which", return_value=None), \
                mock.patch.object(codex.subprocess, "run") as run, self.assertLogs("agente99.codex", "ERROR") as cap:
            self.assertIsNone(codex.texto("p"))
            self.assertIsNone(codex.texto("p"))
            run.assert_not_called()
        self.assertEqual(len(cap.records), 1)  # a segunda chamada nem procura o codex nem loga de novo

    def test_avaliar_roteia_para_o_codex_e_valida_a_resposta(self):
        ia.limpar_cache()
        resposta = json.dumps({"nota": 8, "proposta": "Olá, posso ajudar.", "valor": 900, "prazo_dias": 7})
        with mock.patch.object(codex.subprocess, "run", self.executor(resposta)), \
                mock.patch("urllib.request.urlopen") as rede:
            av = ia.avaliar(projeto(), PERFIL, "modelo-gemini", provedor="codex", modelo_codex="gpt-x")
        self.assertEqual((av["nota"], av["valor"]), (8, 900.0))
        rede.assert_not_called()  # nenhuma API HTTP é usada

    def test_config_aceita_codex_e_flag_sobrepoe_o_provedor(self):
        base = {"nome": "N", "apresentacao": "A", "habilidades": {"go": 1}}
        cfg = config.validar(config._mesclar(config.PADROES, {
            "perfil": base, "url_listagem": "https://x.com/?q={termo}&page={pagina}", "ia": {"provedor": "codex"}}))
        self.assertEqual(cfg["ia"]["provedor"], "codex")
        main = LinhaDeComando.main()
        vistos = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(app, "rodar", side_effect=lambda c, a, b, p: vistos.append(c["ia"]["provedor"])):
            arq = Path(d) / "c.json"
            arq.write_text(json.dumps({"url_listagem": "https://s/projects?q={termo}&page={pagina}",
                                       "perfil": {**PERFIL, "habilidades": {"x": 1}}}))
            self.assertEqual(main(["--config", str(arq), "--ia", "codex"], base=Path(d)), 0)
            self.assertEqual(main(["--config", str(arq)], base=Path(d)), 0)
        self.assertEqual(vistos, ["codex", config.PADROES["ia"]["provedor"]])


class EscopoCurto(unittest.TestCase):
    REGRA = {"valor_max": 1500, "prazo_max_dias": 10, "nota_minima": 5}

    def av(self, **kw):
        return {"valor": 1000.0, "prazo_dias": 7, "nota_final": 6, **kw}

    def test_limites_sao_inclusivos(self):
        self.assertTrue(escopo_curto(self.av(valor=1500.0, prazo_dias=10, nota_final=5), self.REGRA))
        self.assertFalse(escopo_curto(self.av(valor=1501.0), self.REGRA))  # valor acima
        self.assertFalse(escopo_curto(self.av(prazo_dias=11), self.REGRA))  # prazo acima
        self.assertFalse(escopo_curto(self.av(nota_final=4), self.REGRA))  # curto, mas fora do seu perfil

    def test_sem_ia_ou_sem_numeros_nao_afirma(self):
        self.assertFalse(escopo_curto(None, self.REGRA))
        self.assertFalse(escopo_curto(self.av(valor=None), self.REGRA))
        self.assertFalse(escopo_curto(self.av(prazo_dias=None), self.REGRA))

    def test_valor_max_zero_desliga(self):
        self.assertFalse(escopo_curto(self.av(), {**self.REGRA, "valor_max": 0}))

    def test_config_valida_a_regra(self):
        base = {"nome": "N", "apresentacao": "A", "habilidades": {"go": 1}}

        def cfg(regra):
            return config.validar(config._mesclar(config.PADROES, {
                "perfil": base, "url_listagem": "https://x.com/?q={termo}&page={pagina}", "escopo_curto": regra}))
        self.assertEqual(cfg({"valor_max": 800})["escopo_curto"]["prazo_max_dias"], 10)  # mescla com o padrão
        for ruim in ({"valor_max": -1}, {"prazo_max_dias": "10"}, {"nota_minima": True}, {"valor": 1}):
            with self.assertRaises(config.ConfigError, msg=ruim):
                cfg(ruim)

    def test_avaliar_marca_o_projeto_conforme_a_config(self):
        av = {"nota": 7, "valor": 900, "prazo_dias": 5, "resumo": "", "riscos": [], "proposta": "t"}
        for regra, esperado in (({"valor_max": 1500, "prazo_max_dias": 10, "nota_minima": 5}, True),
                                ({"valor_max": 500, "prazo_max_dias": 10, "nota_minima": 5}, False)):
            pr = projeto(pontos=5)
            cfg = config.PADROES | {"perfil": PERFIL, "escopo_curto": regra}
            with mock.patch.object(app.ia, "avaliar", return_value=dict(av)):
                app._avaliar(pr, cfg, True)
            self.assertIs(pr["escopo_curto"], esperado, regra)

    def test_relatorio_e_telegram_mostram_o_destaque(self):
        pr = projeto(pontos=5, motivos=[], orcamento=900, proposta="p", escopo_curto=True,
                     avaliacao={"nota": 7, "nota_final": 7, "penalidade": 0, "prazo_dias": 5, "resumo": "r",
                                "riscos": [], "valor": 900.0, "proposta": "t"})
        pr["situacao"] = "sem alerta"
        outro = projeto(id="2", pontos=5, motivos=[], orcamento=300, proposta="p", avaliacao=None, situacao="sem alerta")
        with tempfile.TemporaryDirectory() as d:
            relatorio.gerar([pr, outro], Path(d) / "r.html", 0)
            doc = (Path(d) / "r.html").read_text(encoding="utf-8")
        self.assertEqual(doc.count("Escopo curto: bom para a primeira avaliação"), 1)  # só no projeto marcado
        self.assertIn("<dt>Escopo curto</dt><dd>1</dd>", doc)
        self.assertIn("★ Escopo curto", telegram.montar_mensagem(pr))
        self.assertNotIn("Escopo curto", telegram.montar_mensagem(outro))


class ProjetoExclusivo(unittest.TestCase):
    AGORA = 1_000_000_000

    def test_parser_le_o_tempo_que_falta_para_abrir(self):
        ps = {p["id"]: p for p in extrair_projetos(FIXTURE.read_text(encoding="utf-8"))}
        self.assertEqual(ps["803928"]["exclusivo_s"], 23 * 3600 + 43 * 60 + 24)
        self.assertIsNone(ps["803622"]["exclusivo_s"])  # card sem a marca é aberto a todos

    def test_marca_sem_tempo_legivel_conta_como_exclusivo(self):
        html = FIXTURE.read_text(encoding="utf-8").replace(
            "Ficará disponível para todos os profissionais em 23h43m24s.", "Projeto reservado.")
        ps = {p["id"]: p for p in extrair_projetos(html)}
        self.assertTrue(ps["803928"]["exclusivo_s"])  # na dúvida, não alerta algo em que não se pode propor

    def test_tempo_so_em_minutos(self):
        html = FIXTURE.read_text(encoding="utf-8").replace("em 23h43m24s.", "em 15m.")
        ps = {p["id"]: p for p in extrair_projetos(html)}
        self.assertEqual(ps["803928"]["exclusivo_s"], 900)

    def test_padrao_e_conta_gratis(self):
        self.assertIs(config.PADROES["alerta"]["conta_premium"], False)

    def rodar(self, premium):
        def pr(pid, exclusivo):
            return projeto(id=pid, titulo=pid, url=f"https://x/{pid}", publicado_em=self.AGORA - 3600,
                           pontos=5, exclusivo_s=exclusivo)
        ps = {p["id"]: p for p in (pr("aberto", None), pr("fechado", 3600))}
        cfg = config.PADROES | {"nota_minima": -99, "perfil": {**PERFIL, "habilidades": {"carta": 3}},
                                "alerta": {**config.PADROES["alerta"], "ativo": False, "conta_premium": premium}}
        args = mock.Mock(arquivo=None, paginas=None, sem_ia=True, sem_alerta=True, enviar_relatorio=False)
        capturado = {}
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(app, "coletar", return_value=ps), \
                mock.patch.object(app, "_ids_a_ignorar", return_value=set()), \
                mock.patch.object(app, "pontuar", lambda p, perfil: None), \
                mock.patch.object(app.time, "time", return_value=self.AGORA), \
                mock.patch.object(app.relatorio, "gerar",
                                  side_effect=lambda itens, c, a=None: capturado.update(ids=[p["id"] for p in itens])):
            app.rodar(cfg, args, Path(d), threading.Event())
            db = banco.abrir(Path(d) / "vistos.db")
            try:
                vistos = {i for i in ps if banco.ja_visto(db, i)}
            finally:
                db.close()
        return set(capturado["ids"]), vistos

    def test_sem_premium_o_exclusivo_nao_e_avaliado_nem_marcado_como_visto(self):
        ids, vistos = self.rodar(premium=False)
        self.assertEqual(ids, {"aberto"})
        self.assertEqual(vistos, {"aberto"})  # sem marca, ele volta quando abrir para todos

    def test_com_premium_o_exclusivo_entra_normalmente(self):
        ids, vistos = self.rodar(premium=True)
        self.assertEqual(ids, {"aberto", "fechado"})
        self.assertEqual(vistos, {"aberto", "fechado"})


class PriorizarRecentes(unittest.TestCase):
    AGORA = 1_000_000_000

    def projetos(self):
        h = 3600
        def pr(pid, horas, pontos):
            return projeto(id=pid, titulo=pid, url=f"https://x/{pid}", publicado_em=self.AGORA - horas * h,
                           pontos=pontos)
        # velho1/velho2 têm mais pontos que os recentes, mas já passaram de 72 h
        return {p["id"]: p for p in (pr("velho1", 500, 9), pr("velho2", 400, 8), pr("novo1", 2, 3),
                                     pr("novo2", 5, 2), pr("novo3", 8, 1), pr("velho3", 300, 7))}

    def rodar(self, max_propostas):
        ps = self.projetos()
        cfg = config.PADROES | {"nota_minima": -99, "max_propostas": max_propostas,
                                "perfil": {**PERFIL, "habilidades": {"carta": 3}},
                                "alerta": {**config.PADROES["alerta"], "ativo": False}}
        args = mock.Mock(arquivo=None, paginas=None, sem_ia=True, sem_alerta=True, enviar_relatorio=False)
        capturado = {}
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(app, "coletar", return_value=ps), \
                mock.patch.object(app, "_ids_a_ignorar", return_value=set()), \
                mock.patch.object(app, "pontuar", lambda p, perfil: None), \
                mock.patch.object(app.time, "time", return_value=self.AGORA), \
                mock.patch.object(app.relatorio, "gerar",
                                  side_effect=lambda itens, c, a=None: capturado.update(ids=[p["id"] for p in itens])):
            app.rodar(cfg, args, Path(d), threading.Event())
            db = banco.abrir(Path(d) / "vistos.db")
            try:
                vistos = {i for i in ps if banco.ja_visto(db, i)}
            finally:
                db.close()
        return capturado["ids"], vistos

    def test_recentes_ocupam_as_vagas_antes_dos_antigos_de_mais_pontos(self):
        ids, _ = self.rodar(3)
        self.assertEqual(set(ids), {"novo1", "novo2", "novo3"})  # sem vaga sobrando, nenhum antigo entra
        ids, _ = self.rodar(4)
        self.assertEqual(set(ids), {"novo1", "novo2", "novo3", "velho1"})  # o antigo de mais pontos completa

    def test_recente_fora_do_corte_nao_e_marcado_como_visto(self):
        ids, vistos = self.rodar(2)
        self.assertEqual(set(ids), {"novo1", "novo2"})
        self.assertNotIn("novo3", vistos)  # recente cortado: volta na próxima rodada
        self.assertTrue({"velho1", "velho2", "velho3", "novo1", "novo2"} <= vistos)  # antigos não voltam

    def test_fronteira_das_72_horas_e_inclusiva_e_idade_desconhecida_conta_como_recente(self):
        cfg = config.PADROES
        limite = cfg["alerta"]["idade_max_horas"] * 3600
        self.assertTrue(app._recente({"publicado_em": self.AGORA - limite}, cfg, self.AGORA))
        self.assertFalse(app._recente({"publicado_em": self.AGORA - limite - 1}, cfg, self.AGORA))
        self.assertTrue(app._recente({"publicado_em": None}, cfg, self.AGORA))

    def test_flag_max_avaliacoes_eleva_os_dois_limites(self):
        main = LinhaDeComando.main()
        vistos = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(app, "rodar", side_effect=lambda c, a, b, p: vistos.append(
                    (c["ia"]["max_avaliacoes"], c["max_propostas"]))):
            arq = Path(d) / "c.json"
            arq.write_text(json.dumps({"url_listagem": "https://s/projects?q={termo}&page={pagina}",
                                       "perfil": {**PERFIL, "habilidades": {"x": 1}}}))
            self.assertEqual(main(["--config", str(arq), "--max-avaliacoes", "50"], base=Path(d)), 0)
            self.assertEqual(main(["--config", str(arq), "--max-avaliacoes", "5"], base=Path(d)), 0)
            self.assertEqual(main(["--config", str(arq)], base=Path(d)), 0)
            self.assertEqual(main(["--config", str(arq), "--max-avaliacoes", "0"], base=Path(d)), 0)  # 0 = ausente
        padrao = (config.PADROES["ia"]["max_avaliacoes"], config.PADROES["max_propostas"])
        self.assertEqual(vistos, [(50, 50), (5, padrao[1]), padrao, padrao])  # nunca reduz max_propostas


class TestarTelegram(unittest.TestCase):
    def test_sem_credenciais_falha_sem_chamar_a_rede(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("urllib.request.urlopen") as u, \
                self.assertLogs("agente99", "ERROR") as cap:
            self.assertEqual(app.testar_telegram(), 1)
            u.assert_not_called()
        self.assertIn("TELEGRAM_BOT_TOKEN", "\n".join(cap.output))  # diz o que falta, não só que falhou

    def test_envia_uma_mensagem_valida_e_devolve_0(self):
        enviados = []
        with mock.patch.object(telegram, "configurado", return_value=True), \
                mock.patch.object(telegram, "enviar", side_effect=lambda p: enviados.append(p) or True):
            self.assertEqual(app.testar_telegram(), 0)
        self.assertEqual(len(enviados), 1)
        msg = telegram.montar_mensagem(enviados[0])  # o exemplo tem de ser montável como alerta real
        self.assertIn("Mensagem de teste", msg)
        self.assertIn("8/10", msg)

    def test_recusa_do_telegram_devolve_1(self):
        with mock.patch.object(telegram, "configurado", return_value=True), \
                mock.patch.object(telegram, "enviar", return_value=False), self.assertLogs("agente99", "ERROR"):
            self.assertEqual(app.testar_telegram(), 1)

    def test_comando_roda_sem_config_json(self):
        main = LinhaDeComando.main()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, "testar_telegram", return_value=0) as t:
            self.assertEqual(main(["--testar-telegram"], base=Path(d)), 0)  # nenhum config.json em d
            t.assert_called_once()


class LogsPublicos(unittest.TestCase):
    def _logs(self, ci):
        ps = {p["id"]: p for p in extrair_projetos(FIXTURE.read_text(encoding="utf-8"))}
        cfg = config.PADROES | {"nota_minima": -99, "perfil": {**PERFIL, "habilidades": {"carta": 3}},
                                "alerta": {**config.PADROES["alerta"], "conta_premium": True, "ativo": False}}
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
                                    "alerta": {**config.PADROES["alerta"], "conta_premium": True, "ativo": False}}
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


BLOCO_BID = ('<div class="generic information">\n\t\tValor médio das propostas: <b>R$\xa01.222,68</b> <br>\n'
             '\t\tDuração média estimada: <b>9 dias</b>\n</div><script>var x = "Valor médio das propostas: R$ 1,00";</script>')


class MercadoDasPropostas(unittest.TestCase):
    """O 99freelas só mostra a média dos concorrentes na página de enviar proposta, e só logado."""

    def test_extrai_valor_e_prazo_medios(self):
        from agente99.parser import extrair_mercado
        self.assertEqual(extrair_mercado(BLOCO_BID), {"valor": 1222.68, "dias": 9})

    def test_pagina_de_visitante_sem_o_bloco_devolve_none(self):
        from agente99.parser import extrair_mercado
        self.assertIsNone(extrair_mercado("<html><body>Enviar proposta</body></html>"))

    def test_limites_usam_o_teto_e_o_piso_do_perfil(self):
        m = limites_do_mercado({"valor": 215.77, "dias": 13}, 1.3, 50)
        self.assertEqual((m["valor_max"], m["dias_max"]), (280, 17))
        self.assertEqual(limites_do_mercado({"valor": 20, "dias": 1}, 1.3, 50)["valor_max"], 50)  # piso do perfil

    def test_ia_acima_do_teto_e_cortada_e_avisa_para_conferir_o_texto(self):
        m = limites_do_mercado({"valor": 1222.68, "dias": 9}, 1.3, 50)
        av = {"valor": 3600, "prazo_dias": 18, "riscos": []}
        limitar_ao_mercado(av, m)
        self.assertEqual((av["valor"], av["prazo_dias"], av["valor_ia"], av["prazo_ia"]), (1580, 12, 3600, 18))
        self.assertIn("Revisar: valor e prazo cortado(s)", av["riscos"][0])

    def test_ia_dentro_do_teto_ou_sem_media_nao_e_alterada(self):
        m = limites_do_mercado({"valor": 1000, "dias": 10}, 1.3, 50)
        av = {"valor": 1200, "prazo_dias": 12, "riscos": []}
        self.assertEqual(limitar_ao_mercado(dict(av), m), av)
        self.assertEqual(limitar_ao_mercado(dict(av), None), av)

    def test_prompt_leva_a_media_e_o_maximo(self):
        capturado = []
        pr = projeto(mercado=limites_do_mercado({"valor": 1222.68, "dias": 9}, 1.3, 50))
        with mock.patch.object(ia.gemini, "texto", side_effect=lambda p, m, t: capturado.append(p) or None):
            ia.avaliar(pr, PERFIL, "m", provedor="gemini")
        self.assertIn("em média R$ 1.223 em 9 dias", capturado[0])
        self.assertIn("no máximo R$ 1.580 e 12 dias", capturado[0])

    def test_avaliar_do_app_corta_o_valor_e_o_orcamento_segue_o_corte(self):
        cfg = config.PADROES | {"perfil": PERFIL}
        pr = projeto(texto="x", mercado=limites_do_mercado({"valor": 1222.68, "dias": 9}, 1.3, 50))
        bruta = {"nota": 8, "nota_final": 8, "penalidade": 0, "resumo": "", "riscos": [],
                 "valor": 3600, "prazo_dias": 18, "proposta": "ok"}
        with mock.patch.object(app.ia, "avaliar", return_value=bruta):
            app._avaliar(pr, cfg, True)
        self.assertEqual((pr["orcamento"], pr["avaliacao"]["prazo_dias"]), (1580, 12))

    def test_ler_mercado_guarda_a_media_com_os_limites(self):
        cfg = config.PADROES | {"perfil": PERFIL, "pausa_segundos": 1}
        pr = projeto()
        with mock.patch.object(app.coleta, "ler_mercado", return_value={"valor": 215.77, "dias": 13}):
            self.assertTrue(app._ler_mercado(pr, cfg, mock.Mock()))
        self.assertEqual((pr["mercado"]["valor_max"], pr["mercado"]["dias_max"]), (280, 17))

    def test_falha_na_pagina_segue_sem_media_e_bloqueio_para_a_leitura(self):
        cfg = config.PADROES | {"perfil": PERFIL, "pausa_segundos": 1}
        for erro, segue in ((urllib.error.URLError("x"), True), (app.Bloqueado("429"), False)):
            pr = projeto()
            with mock.patch.object(app.coleta, "ler_mercado", side_effect=erro):
                self.assertIs(app._ler_mercado(pr, cfg, mock.Mock()), segue)
            self.assertIsNone(pr["mercado"])

    def _rodada_lendo_mercado(self, env, mercado_ativo=True, avaliacoes=2):
        ps = {p["id"]: p for p in extrair_projetos(FIXTURE.read_text(encoding="utf-8"))}
        cfg = config.PADROES | {"nota_minima": -99, "perfil": {**PERFIL, "habilidades": {"carta": 3}},
                                "mercado": {"ativo": mercado_ativo, "teto": 1.3}, "pausa_segundos": 1,
                                "ia": {**config.PADROES["ia"], "ativa": True, "max_avaliacoes": avaliacoes},
                                "alerta": {**config.PADROES["alerta"], "ativo": False, "relatorio_diario": False,
                                           "conta_premium": True}}  # sem isso a fixture perde os exclusivos
        args = mock.Mock(arquivo=None, paginas=None, sem_ia=False, sem_alerta=True, enviar_relatorio=False)
        parar = mock.Mock()
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(app, "coletar", return_value=ps), \
                mock.patch.object(app, "_ids_a_ignorar", return_value=set()), \
                mock.patch.object(app.ia, "avaliar", return_value=None), \
                mock.patch.object(app.coleta, "ler_mercado", return_value={"valor": 100, "dias": 5}) as ler:
            app.rodar(cfg, args, Path(d), parar)
        return ler.call_count

    def test_rodada_le_a_media_so_dos_projetos_que_a_ia_avalia(self):
        self.assertEqual(self._rodada_lendo_mercado({"NN_COOKIE": "c=1"}, avaliacoes=2), 2)

    def test_rodada_nao_le_a_media_sem_cookie_ou_com_a_opcao_desligada(self):
        self.assertEqual(self._rodada_lendo_mercado({}), 0)  # visitante não vê a média
        self.assertEqual(self._rodada_lendo_mercado({"NN_COOKIE": "c=1"}, mercado_ativo=False), 0)

    def test_config_valida_o_teto_do_mercado(self):
        base = {"nome": "N", "apresentacao": "A", "habilidades": {"go": 1}}
        cfg = lambda **kw: config.validar(config._mesclar(config.PADROES, {"perfil": base, "url_listagem": "https://x.com/?q={termo}&page={pagina}", **kw}))  # noqa: E731
        self.assertEqual(cfg()["mercado"], {"ativo": True, "teto": 1.3})
        for ruim in ({"teto": 0.9}, {"teto": True}, {"teto": "1.3"}, {"ativo": "sim"}):
            with self.assertRaises(config.ConfigError, msg=ruim):
                cfg(mercado=ruim)

    def test_relatorio_e_telegram_mostram_a_media_e_o_que_a_ia_sugeria(self):
        ia_ = {"nota": 8, "nota_final": 8, "penalidade": 0, "resumo": "", "riscos": [], "prazo_dias": 12,
               "valor": 1580, "valor_ia": 3600, "prazo_ia": 18, "proposta": "p"}
        pr = projeto(pontos=1, orcamento=1580, proposta="p", avaliacao=ia_, motivos=[],
                     mercado=limites_do_mercado({"valor": 1222.68, "dias": 9}, 1.3, 50))
        card = relatorio._card(pr)
        self.assertIn("R$ 1.223 · 9 dias", card)
        self.assertIn("IA sugeria", card)
        self.assertIn("R$ 3.600 · 18 dias", card)
        self.assertIn("média dos concorrentes: R$ 1223 em 9 dias", telegram.montar_mensagem(pr))
        sem = relatorio._card({**pr, "mercado": None})
        self.assertIn("indisponível", sem)
        self.assertNotIn("Média dos concorrentes", relatorio._card({k: v for k, v in pr.items() if k != "mercado"}))


if __name__ == "__main__":
    unittest.main()