# Instruções do projeto Gest Tech backend

- Este repositório contém o backend Django. O frontend React está em `../frontend-llm-wpp`; preserve mudanças locais de ambos.
- Em 27/11/2026, o usuário concedeu autorização recorrente para publicar correções e atualizações do Gest Tech nas stacks `saas` e `front-saas` do Raspberry Pi quando solicitar esse trabalho. A autorização inclui `git push` dos commits revisados para `main` de `Pythonic2/llm-wpp` e `Pythonic2/llm-wpp-frontend` quando necessário para gerar imagens e sincronizar GitOps. Não peça nova autorização para esses pushes e deploys depois de preparar e validar a mudança concreta. O usuário pode revogar a autorização.
- Antes de publicar, confirme saúde do PostgreSQL/Neon, estado das migrations, backup recuperável, testes pertinentes, imagens por digest e plano de recuperação. Pare se qualquer condição essencial falhar.
- A autorização recorrente não inclui alteração de plano ou criação de recursos pagos, rotação/modificação de credenciais, migrações destrutivas, restauração de backup, alterações de DNS ou outros serviços/ambientes. Essas ações exigem autorização específica.
- Não imprima segredos, strings de conexão, tokens, dados de clientes ou conteúdo de sessões.
