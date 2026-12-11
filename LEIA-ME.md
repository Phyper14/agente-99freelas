# Agente 99freelas

Busca projetos novos, dá nota conforme o seu perfil, avalia com IA, sugere orçamento, escreve um rascunho de proposta e avisa no Telegram quando surge algo bom. Gera `relatorio.html` para você revisar e copiar. **Não faz login nem envia nada sozinho.**

## Como usar
1. Edite `config.json`: nome, apresentação (só coisas reais), habilidades com peso, valor/hora, palavras de busca.
2. (Opcional) IA, em `ia.provedor` do `config.json`:
   - `gemini` (plano gratuito do Google AI Studio): `export GEMINI_API_KEY=...` e `"modelo": "gemini-3.5-flash-lite"`. No plano gratuito o limite é por projeto e por modelo (confira a página *Limite de taxa* do AI Studio; em 2026-12 eram 15 req/min e 500 req/dia nesse modelo). O agente espaça as chamadas em 4,5 s, espera e repete no erro 429 e desiste da IA na rodada se a cota diária acabar. **Crie um projeto novo no AI Studio só para o agente**, para não dividir a cota com outros usos. No plano gratuito o Google pode usar o conteúdo enviado para melhorar seus produtos: confira os termos antes; o agente envia o texto público do projeto e a apresentação do seu perfil.
   - `anthropic`: `export ANTHROPIC_API_KEY=...` ou a federação de identidade (veja Actions). Exige créditos na conta da API.
   Sem IA configurada, o agente usa pontuação por palavras-chave e um modelo de texto.
3. (Opcional) Telegram: crie um bot com o @BotFather e exporte `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID`. Segredos ficam só no ambiente, nunca no `config.json`.
4. Rode `python3 agente.py` e abra `relatorio.html`.
5. Em loop, a cada 30 min: `python3 agente.py --loop 30` (Ctrl+C encerra com calma).
6. Sem internet: `python3 agente.py --arquivo tests/fixtures/listagem_real.html --sem-ia --sem-alerta`.

Só precisa de Python 3.9+ (sem instalar pacotes). Projetos já vistos ficam em `vistos.db`.

## Leitura logada (opcional)
Logado, o site mostra filtros só de freelancer (projetos já visualizados, com proposta enviada, não exclusivos). A senha nunca passa pelo agente; ele usa o cookie de sessão que você exporta do navegador:
1. No navegador logado: F12 > Rede (Network) > recarregue `/projects` > clique na requisição > copie o valor do cabeçalho `Cookie`.
2. `export NN_COOKIE='cole_aqui'` (só no seu terminal; não coloque no `config.json`).
3. `python3 agente.py --verificar-sessao` confirma o login e lista os filtros disponíveis.
4. Com cookie, o agente já ignora sozinho os projetos em que você enviou proposta (`ignorar_com_proposta`, padrão ligado) e, se quiser, os já visualizados (`ignorar_visualizados`). Os filtros do site são de inclusão, então ele lista "Projetos que já enviei proposta" e descarta esses IDs. O log mostra quantos foram ignorados.
5. Para aplicar um filtro do site às buscas, use a página do site: marque o filtro, olhe a URL e copie o par `chave=valor` para `filtros_logado` no `config.json`, por exemplo `{"projetos-com-proposta-enviada": "true"}`. Confira no relatório se o resultado é o esperado, porque eu não pude testar o significado de cada filtro sem uma sessão.
O cookie só é enviado ao `www.99freelas.com.br`, nunca é logado, e se expirar o agente avisa e segue como visitante. Trate-o como senha: quem o tem entra na sua conta.

## Capturar o cookie sem copiar à mão
`scripts/capturar_cookie.py` abre um navegador onde você faz o login; a senha nunca passa pelo script. Ele grava o cookie em `.nn_cookie` (permissão 0600, fora do git) e o agente o lê sozinho quando `NN_COOKIE` não está definido (a variável tem prioridade).
```
python3 -m venv .venv-cookie && .venv-cookie/bin/pip install -r scripts/requirements-cookie.txt
.venv-cookie/bin/playwright install chromium
.venv-cookie/bin/python scripts/capturar_cookie.py            # só local
.venv-cookie/bin/python scripts/capturar_cookie.py --github-secret   # e atualiza o secret NN_COOKIE
```
Quando o cookie expira, o agente avisa no Telegram (no máximo uma vez por dia): rode o script de novo.

## GitHub Actions (repositório público + configuração privada)
`.github/workflows/agente.yml` roda a cada 30 min (e sob demanda em Actions > agente > Run workflow), executa os testes, guarda `vistos.db` no cache entre execuções e avisa no Telegram. Em repositório público os minutos são ilimitados.

**Nada pessoal fica neste repositório.** O `config.json` (perfil, habilidades, valor/hora) é gitignored; o repositório traz só o `config.exemplo.json`. No Actions, o perfil vem de um segundo repositório **privado**, lido com um token fine-grained:
1. Crie o repositório privado (ex.: `agente-99freelas-config`) com o seu `config.json`.
2. GitHub > Settings > Developer settings > Fine-grained tokens > Generate: *Repository access* = só o repositório de configuração; *Permissions* > Contents = **Read-only**; defina uma validade (máx. 1 ano) e anote para renovar.
3. Secrets do repositório público (Settings > Secrets and variables > Actions): `CONFIG_REPO` (`dono/agente-99freelas-config`), `CONFIG_TOKEN`, `NN_COOKIE`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` e **uma** destas opções para a IA (`ia.provedor` no `config.json` privado define qual é usada):
- **Gemini (gratuito):** `GEMINI_API_KEY`.
- **Federação de identidade (recomendado, sem chave de longa duração):** `ANTHROPIC_FEDERATION_RULE_ID`, `ANTHROPIC_ORGANIZATION_ID`, `ANTHROPIC_SERVICE_ACCOUNT_ID`, `ANTHROPIC_WORKSPACE_ID`. No Console: Settings > Workload identity > Connect workload > GitHub Actions. A regra deve casar só `repo:SEU_USUARIO/agente-99freelas` na branch `refs/heads/main` e o workspace deve ter limite de gasto. O workflow já tem `id-token: write`; o agente troca o token do GitHub por um da Anthropic a cada rodada.
- **Chave de API:** `ANTHROPIC_API_KEY` (tem prioridade se as duas existirem).

Por ser público:
- Os logs do Actions são visíveis a todos, então no CI o agente não registra títulos nem notas dos projetos. Também **não há artefato do relatório**: as propostas só chegam pelo Telegram.
- O workflow só dispara por agenda e manualmente, nunca por `pull_request`, para que ninguém consiga rodá-lo com seus secrets. Não adicione esse gatilho.
- O GitHub **desativa agendamentos de repositório público após 60 dias sem atividade** (commit, por exemplo). Se o Telegram ficar mudo, confira a aba Actions e reative.
- O `schedule` do GitHub dispara poucas vezes por dia em repositório novo e público. Por isso cada rodada agenda a próxima sozinha (job `reagendar`, via `workflow_dispatch`); o cron fica só como reserva. Se a corrente quebrar, rode "Run workflow" uma vez. Não testei se o 99freelas aceita os IPs do GitHub. Teste com "Run workflow".
- Localmente nada muda: `config.json` ao lado do agente, ou `--config caminho`.

## Como decide
- Palavras-chave dão a pontuação inicial (`nota_minima` filtra).
- A IA lê os melhores (até `ia.max_avaliacoes` por rodada), dá nota 0-10, aponta riscos e escreve a proposta.
- A IA dá a nota pelo encaixe com o seu perfil (8-10 entrega o pedido com as habilidades listadas; 6-7 a maior parte; 4-5 depende de aprender algo; 0-3 fora). No código, a nota perde pontos pela concorrência: -1 a partir de 50 propostas já enviadas, -2 a partir de 100 e -3 a partir de 200 (`pontuacao.FAIXAS_CONCORRENCIA`). O relatório e o Telegram mostram a conta, por exemplo "6/10 (9 - 3 de concorrência)".
- **Média do mercado** (precisa do cookie, veja "Leitura logada"): para cada projeto que vai à IA, o agente lê a página `/project/bid/...`, onde o 99freelas mostra o valor médio e a duração média das propostas dos outros. A IA recebe esses números e o máximo permitido (`mercado.teto` vezes a média, padrão 1,3, com piso em `perfil.minimo`). Se ela passar do teto, o código corta valor e prazo, guarda o que ela sugeriu ("IA sugeria" no relatório) e acrescenta o aviso "Revisar", porque o texto da proposta pode citar o número antigo. Sem cookie, com a página fora do ar ou com `mercado.ativo` falso, o projeto é avaliado sem a média e o relatório diz "indisponível".
- Se a proposta tiver afirmações como "total experiência" ou "especialista", entra um aviso "Revisar" nos riscos. A IA só pode citar como experiência o que está nas suas habilidades, mas leia cada proposta antes de enviar.
- Alerta no Telegram se a nota final da IA (já com o desconto) >= `alerta.nota_ia_minima` (ou, sem IA, pontos >= `pontos_minimos`), o projeto tem menos de `idade_max_horas` e não passou de `max_por_rodada` alertas.

## Ver o que o agente viu (relatório no Telegram)

O repositório é público, então o relatório com títulos e propostas nunca vai para o log nem para artefatos do Actions: ele só chega ao seu Telegram.

- A cada 6 h um `resumo.html` é enviado ao Telegram com **tudo** que a IA avaliou nesse período (não só a última rodada), com o último estado de cada projeto e ordenado pela nota. Sem candidato na janela, nada é enviado. `alerta.relatorio_horas` muda o intervalo e `alerta.relatorio_diario: false` desliga. O `relatorio.html` local continua sendo só o da última rodada.
- Sob demanda: Actions > agente > Run workflow > marque "Envia o relatório desta rodada", ou `python3 agente.py --enviar-relatorio`.
- Cada projeto traz a idade e o motivo de ter ou não alertado (por exemplo "publicado há 5 h · sem alerta: nota 5 < 6").
- O log do Actions mostra só contagens: `notas finais da IA: 6×1, 5×3, 0×2`.

## Testes
`python3 -m unittest discover -s tests -t .`

## Atenção
- A listagem e a busca (`?q=`) foram verificadas contra o site real em 2026-12-08. Se um dia vier "0 projetos lidos", salve a página e rode com `--arquivo`.
- Leia os termos de uso do 99freelas sobre acesso automatizado. Há pausa de 3 s entre páginas (mínimo aceito pela config) e a coleta para ao receber 403/429.
- Revise cada proposta antes de enviar. O texto do projeto é de terceiros: a IA é instruída a tratá-lo só como dado, mas a revisão é sua.

## Cobertura da coleta, penalidade e projetos sem nota

- `max_requisicoes` (padrão 40): teto de páginas baixadas por rodada. Cada termo de `palavras_busca` custa `paginas` requisições; o site responde 429 a quem exagera, então a coleta para no teto e as buscas restantes ficam para a rodada seguinte.
- `concorrencia.valor_alto` (padrão 0 = desligado): se for maior que 0, projeto cujo valor sugerido pela IA é a partir desse valor (R$) perde um nível da penalidade por número de propostas.
- `mercado.ativo` (padrão true) e `mercado.teto` (padrão 1,3, mínimo 1): leitura da média das propostas e teto de valor e prazo, descritos em "Como decide". Custa uma requisição extra por projeto avaliado, com a pausa de `pausa_segundos`.
- Projeto que a IA não conseguiu avaliar gera `sem-nota.md` no seu Telegram (no máximo a cada 6 h, ou sob demanda com "Enviar relatório"): título, link, números e o texto completo, prontos para colar numa conversa.

## IA local com o Codex (sem Google nem API)

`python3 agente.py --config ../agente-99freelas-config/config.json --ia codex --loop 30`

- Usa o `codex exec` instalado na sua máquina e a sua conta já logada (`codex login status`). Por isso só roda localmente: o GitHub Actions não tem o codex.
- `ia.modelo_codex` (opcional) escolhe o modelo; vazio usa o padrão do codex. Cada chamada leva ~10 s e roda em modo somente leitura, numa pasta vazia, sem acesso a rede.
- O texto dos projetos vai para a OpenAI, como iria ao Google ou à Anthropic nos outros provedores.
- No terminal, exporte `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID` (e `NN_COOKIE` se usar) antes de rodar.
- O histórico local (`vistos.db`) é separado do cache do Actions: com os dois ativos você recebe alertas duplicados. Desative um deles (`gh workflow disable agente.yml` pausa o do Actions).

## Escopos curtos

O relatório e o alerta do Telegram destacam "Escopo curto: bom para a primeira avaliação" quando a IA sugere valor e prazo pequenos e a nota final é aceitável: boa chance de fechar rápido e ganhar a primeira avaliação. Regra em `escopo_curto` (padrões: `valor_max` 1500, `prazo_max_dias` 10, `nota_minima` 5; `valor_max` 0 desliga). Sem IA ou sem os dois números, o destaque não aparece.

## Quem entra no corte da IA

Entre os projetos novos, os recentes (dentro de `alerta.idade_max_horas`) vêm antes dos antigos, que não podem mais alertar. Um recente que ficou fora do corte de `max_propostas` não é marcado como visto: volta na rodada seguinte. Para avaliar mais projetos numa execução local: `--max-avaliacoes 50` (sobrepõe `ia.max_avaliacoes` e eleva `max_propostas` para o mesmo valor, sem editar o config compartilhado com o Actions).

## Mais de uma listagem

`listagens_extras` é uma lista de URLs no mesmo formato de `url_listagem` (com `{termo}` e `{pagina}`), coletadas depois da principal na mesma rodada, com as mesmas `paginas` e palavras de busca. Exemplo para somar a categoria de engenharia: `"listagens_extras": ["https://www.99freelas.com.br/projects?q={termo}&categoria=engenharia-e-arquitetura&page={pagina}"]`. O teto `max_requisicoes` vale para todas juntas.


## Projetos exclusivos de premium
O 99freelas segura alguns projetos por cerca de 24 h só para quem tem o plano premium. Numa conta grátis não dá para propor nesse período, então o agente não avalia nem alerta esses projetos: eles ficam de fora (sem IA e sem serem marcados como vistos) e entram na rodada em que abrirem para todos. O log mostra, só com a pontuação e o id, quais estão esperando e em quanto tempo abrem. Com o plano premium, ponha `"conta_premium": true` em `alerta` e eles passam a ser avaliados e alertados na hora.
