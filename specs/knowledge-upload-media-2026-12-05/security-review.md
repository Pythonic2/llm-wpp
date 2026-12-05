# Revisão de segurança

- O worker já processa documentos de todas as empresas via banco; montar o volume `saas_media_data` no mesmo caminho usado pelo backend não cria um novo papel nem uma nova rota pública. A API continua validando empresa e papel antes do upload ou reprocessamento.
- A correção não altera credenciais, permissões de arquivos, webhooks ou contratos de pagamento. O Compose expandido foi comparado em memória com as variáveis efetivas dos três containers, sem divergências.
- O arquivo indicado existe no backend e falta no worker, confirmando a falha de armazenamento compartilhado. Após o deploy, verificar apenas existência/leitura, sem imprimir o conteúdo.
- O documento encontrado está `failed`; a recuperação deve reenfileirar somente esse ID depois que o worker montar o volume. Não repetir automaticamente se outro erro surgir.
- O backup de 05/12/2026 é privado (0600), legível por `pg_restore --list` e por leitura integral. A restauração de dados não faz parte deste fluxo.
