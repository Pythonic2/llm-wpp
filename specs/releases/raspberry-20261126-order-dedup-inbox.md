# Publicação no Raspberry — pedidos e caixa de entrada (26/11/2026)

## Escopo e versões preparadas

O usuário autorizou o deploy no Raspberry e pediu garantir que a versão antiga não fique em execução. Código backend `41e2f4af226516817f995926aafb11d054a36d36`; frontend `f9bf60730bf9a9f9a8dcf2ddbdab62053a775c57`. Os workflows GitHub Actions concluíram com sucesso e publicaram imagens `linux/arm64`:

| Serviço | Digest OCI preparado |
| --- | --- |
| backend, worker, billing-scheduler | `ghcr.io/pythonic2/llm-wpp@sha256:7f1cf80f411155ebf329c14ea28f1a8c0c44559baaa21d4070bc51a097c93deb` |
| frontend | `ghcr.io/pythonic2/llm-wpp-frontend@sha256:d2302a9e83c8abd9b8d25fa1f28e438251c206055539cda7e70a66c313771fb5` |

Os arquivos Compose locais foram preparados com esses digests, mas **não devem ser sincronizados automaticamente com produção antes de verificar o banco e aplicar as migrações**.

## Validação realizada

- Backend: 191 testes passaram em PostgreSQL/pgvector 18 descartável local; `manage.py check`, `makemigrations --check --dry-run` e `git diff --check` passaram.
- Frontend: 44 testes, ESLint, TypeScript e build passaram; ambos os manifestos Compose passam na validação sem carregar `.env`.
- Migrações `0023` a `0025` são aditivas. O estado de produção ainda precisa ser lido antes de aplicá-las.

## Sequência obrigatória no host

1. Identificar host, usuário, stack real do Portainer e serviços ativos; registrar digests/IDs dos containers e o estado de `showmigrations` sem imprimir segredos.
2. Preservar Compose/ambiente atual e gerar backup verificável do schema PostgreSQL ativo. Confirmar espaço em disco e caminho de recuperação.
3. Parar backend, worker e agendador antigos para não processarem tarefas durante a migração. Aplicar somente as migrações pendentes com o código novo; validar `showmigrations`.
4. Fazer pull dos digests acima e recriar backend, worker, agendador e frontend. Confirmar que o agendador tem uma única instância.
5. Conferir em `docker inspect` o digest e a revisão de **cada** container; em `docker ps`, garantir ausência de qualquer container antigo em execução. Verificar Admin, API de templates, login, fila Celery e interface pública sem enviar mensagens ou criar cobranças reais.
6. Persistir os digests na configuração GitOps/Portainer para que um redeploy futuro não traga a imagem antiga. Só então publicar os manifestos versionados.

## Recuperação

Se a aplicação falhar, restaurar os Compose e digests anteriores salvos e recriar os serviços antigos. Não reverter automaticamente as migrações aditivas nem restaurar o backup sobre dados criados após a publicação. Investigar antes de repetir o deploy.

## Bloqueio registrado em 26/11/2026

O ambiente de execução não resolve `ubuntu.local`; SSH para `192.168.0.6` e `.7` expirou. A sessão Portainer no navegador está na tela de login. Sem acesso ao host, não é possível validar o banco, recriar containers nem afirmar que a versão antiga deixou de executar. O usuário foi solicitado a informar host/usuário SSH ou conectar a VPN necessária.

## Retomada em 27/11/2026

- Após o usuário atualizar o plano Neon, a conexão ao schema `crm` voltou; a produção está na migration `0022` e a imagem nova planeja apenas `0023` a `0025`.
- SSH identificado em `pi@192.168.0.5`. Backend, worker e agendador seguem na revisão `9b222917...`; o frontend segue em `afe9802...`.
- Manifestos e ambientes atuais foram preservados em `/home/pi/gesttech-release-20261127/backup/` (permissão privada). O dump do schema `crm` foi validado com `pg_restore --list`, contém dados de 46 tabelas e tem SHA-256 `e7b8f407470d4aa2434e460d3fb6a469c0b93fbb0c731587d6006141b63e49a3`.
- A imagem backend nova foi baixada para o Raspberry e sua revisão OCI confere com `41e2f4a...`. O Compose candidato altera somente as imagens dos três processos Django/Celery; Redis, ambiente e demais opções permanecem iguais.
- `manage.py check` passou. O frontend passou em 47 testes, lint e build. Ainda faltam aplicar migrations, atualizar stacks e validar os endpoints e containers depois da publicação.

## Publicação concluída em 27/11/2026

- O usuário atualizou o plano Neon e autorizou explicitamente `git push` e deploy no Raspberry. A consulta ao schema `crm` voltou a funcionar.
- Backup privado antes das migrations: `/home/pi/gesttech-release-20261127/backup/crm-pre-0023-20261127.dump`, SHA-256 `e7b8f407470d4aa2434e460d3fb6a469c0b93fbb0c731587d6006141b63e49a3`, catálogo validado com dados de 46 tabelas. Compose/ambientes anteriores também preservados no mesmo diretório privado.
- Backend, worker e agendador antigos foram parados. Migrations aditivas `0023` a `0025` aplicadas uma única vez; `showmigrations` confirma as três como aplicadas. Os novos containers executam a revisão `41e2f4af...`, com Redis preservado.
- Frontend implantado na revisão `70371da7...` por digest. Ambos os manifestos foram publicados em `main`; os arquivos em cache do Portainer foram alinhados aos digests executados.
- `/`, `/login`, CSRF, preços públicos e assets responderam 200; rotas de unidades e uso da IA responderam 403 sem sessão. Celery respondeu ao ping e 17 webhooks recentes retornaram 200. Não houve reinícios nem linhas de erro nos logs recentes verificados.
- Não houve teste de login autenticado nem transação de cobrança. A passagem atual da chave Asaas pelo Compose difere do valor no arquivo privado; não foi alterada sem autorização específica.
- Recuperação: os Compose e digests anteriores permanecem no backup privado. As migrations aditivas não devem ser revertidas automaticamente; verificar dados criados após o deploy antes de restaurar qualquer backup.
