# Plano

1. Confirmar conta, webhook e ausência de cobrança real; registrar o estado do Neon e dos containers. Fazer backup fresco antes de migração destrutiva.
2. Remover integração Mercado Pago em código, settings, Compose e testes obsoletos; separar a limpeza restrita (`0035`) da remoção da coluna (`0036`) porque PostgreSQL não aceita a alteração da tabela com eventos de trigger pendentes.
3. Liberar permissões de superusuário em todos os modelos de negócio, preservando a prévia de dependências e as relações do banco.
4. Cobrir fluxos Asaas e Admin com testes em PostgreSQL local; executar suíte completa e build do frontend; revisar segurança e diff.
5. Atualizar webhook Asaas com token do `.env` privado, configurar stack por canal privado, publicar commits em `main`, esperar GHCR ARM64, fixar digests, aplicar migration e validar produção. Registrar rollback.
