# Plano

1. Introduzir flag segura para a integração comercial Asaas, desabilitada por padrão; proteger lista, conexão, revisão e criação de checkout no backend.
2. Mostrar somente Mercado Pago na UI comercial; manter cobrança Gest Tech no Asaas separada. Ocultar OAuth não configurado e iniciar no ambiente sandbox.
3. Cobrir bloqueio de Asaas e preservação dos testes de histórico/assinatura; executar suíte Django em PostgreSQL/pgvector e Redis isolados, suíte/frontend, lint e build.
4. Usar o par de sandbox autorizado em arquivo privado para validar Mercado Pago, sem registrá-lo em código, logs ou arquivos versionados; revogar após a validação.
5. Ensaiar migrations sobre backup isolado, revisar segurança e, se todos os gates passarem, fixar digests novos em `saas` e `front-saas`, verificar saúde e documentar recuperação.
