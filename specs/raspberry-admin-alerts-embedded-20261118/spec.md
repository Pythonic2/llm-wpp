# Admin, confirmações e Embedded Signup — 18/11/2026

## Objetivo e limites

- Superusuários devem visualizar todos os models de `saas` no Django Admin. Usuários staff comuns não recebem acesso global a dados de outras empresas ou registros de cobrança.
- As confirmações de ações no frontend devem usar o diálogo visual de remoção de pessoas da equipe. O checkout local do frontend já contém `ConfirmProvider` e substituições das confirmações; preservar esse diff preexistente e validá-lo antes de publicar.
- Restaurar a configuração pública do Embedded Signup no Compose do Raspberry quando as variáveis Meta estiverem ausentes ou vazias. Preservar o segredo Meta e a chave Fernet já existentes.

## Cenários e critérios de aceitação

1. Superusuário vê os 35 models do app no índice do Admin; staff não ganha acesso global.
2. Nenhuma chamada nativa de `alert()` ou `window.confirm()` permanece no frontend. As ações destrutivas existentes usam o diálogo com alvo e botão explícito de confirmação.
3. Backend e worker recebem os IDs públicos da configuração Meta V4 documentada, mesmo quando `META_APP_ID` ou `META_EMBEDDED_SIGNUP_CONFIG_ID` estiverem vazios no ambiente da stack.
4. Se faltar segredo ou chave, a rota autenticada de configuração informa apenas os nomes das variáveis ausentes e não cria uma tentativa de cadastro.
5. Após o deploy, a rota de configuração retorna dados ao administrador autorizado. Não concluir uma conexão com número real durante a verificação.

## Plano e matriz de validação

| Risco | Verificação | Recuperação |
| --- | --- | --- |
| Exposição de dados entre empresas | Teste do índice Admin e testes de permissão existentes | Não ampliar permissões de staff |
| Configuração Meta ainda incompleta | Teste da rota; conferir presença das quatro variáveis sem imprimir valores | Restaurar stack anterior; manter chave Fernet |
| Regressão visual | Testes e build do frontend; busca por alerts nativos | Restaurar imagem frontend anterior |
| Imagem ou serviço ARM64 falhar | `docker compose config`, saúde dos containers, HTTP local/público | Restaurar Compose e imagens anteriores, sem reverter migrations |

## Publicação

Autorização recebida para deploy somente no Raspberry. Confirmar acesso ao host e backup antes de trocar qualquer container. Não alterar banco, segredos, Cloud Run ou Meta durante este trabalho.

## Resultado da publicação

- O backend de produção estava na revisão `9b22291`, com 29 models e 18 sem registro no Admin. A imagem local `llm-wpp:pi-admin-20261118` foi construída sobre essa revisão com registros adicionais somente de leitura para superusuários. A imagem local `llm-wpp-frontend:pi-dialogs-20261118` contém apenas as mudanças de confirmação visual do frontend; alterações locais de unidades de negócio ficaram fora da imagem.
- As imagens foram construídas e aplicadas diretamente no Raspberry, sem push nem GHCR. Backend, worker e agendador usam a nova imagem. O frontend usa a imagem de diálogos. Redis foi preservado.
- Configurações efetivas do Django: os quatro nomes necessários ao Embedded Signup estão presentes. O índice Admin lista 29 de 29 models para superusuários. HTTP local do backend e frontend: 200; rota pública `/numbers`: 200. A migration mais recente continua `saas.0019`.
- Testes do checkout backend com SQLite isolado: 25 passaram nos arquivos focais. Testes do pacote frontend isolado: 36 passaram; build passou. `manage.py check` na imagem backend passou. A conexão real de número na Meta não foi executada.
- Backups das stacks anteriores estão em `/home/pi/llm-wpp-stack-inspect-20261118` e `/home/pi/llm-wpp-frontend-stack-inspect-20261118`; Compose ativo e cópias do Portainer foram alinhados às imagens implantadas. As imagens antigas permanecem locais para recuperação.
- A revisão GitOps remota não foi atualizada; um sincronismo futuro pode substituir as tags locais. O arquivo `stack.env` contém um valor com `$` que o Compose interpola quando lido com `--env-file`; o deploy carregou as variáveis literalmente pelo processo para preservar os valores.

## Revisão de segurança e limites

- Os 18 registros adicionados à imagem de produção exigem `is_superuser` para visualizar e recusam inclusão, alteração e exclusão. A versão local completa continua com 35 de 35 models registrados; nenhuma permissão de staff comum foi ampliada.
- A rota de configuração do cadastro permanece autenticada e limitada ao administrador da empresa. O diagnóstico novo no checkout mostra somente nomes de variáveis ausentes, sem seus valores. A imagem de produção usa o código anterior dessa rota; a restauração ocorreu pelas variáveis da stack.
- O fluxo visual de confirmação é uma barreira de interface. O servidor continua validando autorização e regras de exclusão. Não houve alteração em dados de clientes, chaves ou tokens de WhatsApp.
- Ao validar o Compose com `--env-file`, um aviso exibiu conteúdo com aparência de credencial associado a `ASAAS_API_KEY`. O valor não está reproduzido neste documento. Recomenda-se rotacionar essa chave no provedor e atualizar a stack em uma operação autorizada. Os comandos seguintes impediram a interpolação e verificaram que os segredos efetivos dos serviços não mudaram.
- Suíte backend completa em SQLite isolado: 158 passaram, 1 ignorado, 1 falhou no teste preexistente de edição de schema SQLite durante transação (`test_timestamp_backfill_preserves_existing_values`). Isso não indica falha na imagem publicada, que não executou migrations. A interface autenticada deixou de mostrar o erro de configuração após o deploy, mas nenhuma conexão real foi feita na Meta.
