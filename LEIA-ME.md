# Agente 99freelas

Busca projetos novos, dá nota conforme o seu perfil, avalia com IA, sugere orçamento, escreve um rascunho de proposta e avisa no Telegram quando surge algo bom. Gera `relatorio.html` para você revisar e copiar. **Não faz login nem envia nada sozinho.**

## Como usar
1. Edite `config.json`: nome, apresentação (só coisas reais), habilidades com peso, valor/hora, palavras de busca.
2. (Opcional) IA: `export ANTHROPIC_API_KEY=...`. Sem a chave, usa pontuação por palavras-chave e um modelo de texto.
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
3. Secrets do repositório público (Settings > Secrets and variables > Actions): `CONFIG_REPO` (`dono/agente-99freelas-config`), `CONFIG_TOKEN`, `NN_COOKIE`, `ANTHROPIC_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.

Por ser público:
- Os logs do Actions são visíveis a todos, então no CI o agente não registra títulos nem notas dos projetos. Também **não há artefato do relatório**: as propostas só chegam pelo Telegram.
- O workflow só dispara por agenda e manualmente, nunca por `pull_request`, para que ninguém consiga rodá-lo com seus secrets. Não adicione esse gatilho.
- O GitHub **desativa agendamentos de repositório público após 60 dias sem atividade** (commit, por exemplo). Se o Telegram ficar mudo, confira a aba Actions e reative.
- O GitHub pode atrasar ou pular execuções agendadas, e não testei se o 99freelas aceita os IPs do GitHub. Teste com "Run workflow".
- Localmente nada muda: `config.json` ao lado do agente, ou `--config caminho`.

## Como decide
- Palavras-chave dão a pontuação inicial (`nota_minima` filtra).
- A IA lê os melhores (até `ia.max_avaliacoes` por rodada), dá nota 0-10, aponta riscos e escreve a proposta.
- Alerta no Telegram se a nota da IA >= `alerta.nota_ia_minima` (ou, sem IA, pontos >= `pontos_minimos`), o projeto tem menos de `idade_max_horas` e não passou de `max_por_rodada` alertas.

## Testes
`python3 -m unittest discover -s tests -t .`

## Atenção
- A listagem e a busca (`?q=`) foram verificadas contra o site real em 2026-12-08. Se um dia vier "0 projetos lidos", salve a página e rode com `--arquivo`.
- Leia os termos de uso do 99freelas sobre acesso automatizado. Há pausa de 3 s entre páginas (mínimo aceito pela config) e a coleta para ao receber 403/429.
- Revise cada proposta antes de enviar. O texto do projeto é de terceiros: a IA é instruída a tratá-lo só como dado, mas a revisão é sua.
