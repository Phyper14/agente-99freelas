"""Chamada ao `codex exec` (Codex CLI) instalado na sua máquina, com a sua conta já logada.

Só funciona localmente: o runner do GitHub Actions não tem o codex nem a sua sessão. O texto do
projeto vai para a OpenAI, como iria para o Google ou a Anthropic nos outros provedores."""
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger("agente99.codex")
TIMEOUT_S = 240
_estado = {"indisponivel": False}


def limpar():
    _estado["indisponivel"] = False


def _comando(modelo, saida):
    cmd = ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "-o", str(saida)]
    if modelo:
        cmd += ["-m", modelo]
    return cmd + ["-"]  # o prompt vai pelo stdin: nunca aparece na lista de processos


def texto(prompt, modelo="", timeout=TIMEOUT_S):
    """Texto da resposta, ou None. Sem codex instalado, desiste pelo resto da rodada."""
    if _estado["indisponivel"]:
        return None
    if shutil.which("codex") is None:
        _estado["indisponivel"] = True
        log.error("codex não encontrado no PATH; seguindo sem IA até o fim da rodada")
        return None
    with tempfile.TemporaryDirectory() as pasta:
        saida = Path(pasta) / "resposta.txt"
        try:
            # cwd numa pasta vazia: o codex não deve passear pelo repositório nem por arquivos seus.
            r = subprocess.run(_comando(modelo, saida), input=prompt, text=True, capture_output=True,
                               timeout=timeout, cwd=pasta, check=False)
        except subprocess.TimeoutExpired:
            log.warning("codex excedeu %ss", timeout)
            return None
        except OSError as e:
            log.warning("codex falhou ao iniciar (%s)", type(e).__name__)
            return None
        if r.returncode != 0:
            log.warning("codex falhou: código de saída %s (está logado? rode `codex login status`)", r.returncode)
            return None
        try:
            return saida.read_text(encoding="utf-8")
        except OSError:
            log.warning("codex terminou sem escrever a resposta")
            return None
