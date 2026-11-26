# Plano

1. Incluir IDs das mensagens no contexto estruturado enviado à análise e exigir que a IA aponte a mensagem que contém a solicitação concreta.
2. Validar o ID retornado e vincular o pedido somente a uma mensagem recebida da conversa atual.
3. Preservar a restrição única existente em banco e testar reanálise, nova solicitação e isolamento entre empresas.
4. Verificar testes, compatibilidade do contrato interno, segurança e diff. Publicação e limpeza de duplicatas antigas ficam fora deste incremento.
