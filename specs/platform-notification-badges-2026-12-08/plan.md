# Plano e arquitetura

1. Criar cursor de leitura por usuário/conversa e migração aditiva.
2. Expor resumo autenticado por empresa e endpoint para avançar cursor até mensagem recebida e verificada.
3. Incluir contagem por conversa na lista, sem consultar uma vez por linha.
4. Usar polling no AppShell para badges e aviso transitório; marcar leitura somente após mensagem carregada na caixa aberta.
5. Testar backend e frontend, revisar isolamento de dados, concorrência e regressões.

O polling reaproveita React Query e evita uma conexão persistente por usuário. O atraso máximo esperado é o intervalo de 15 segundos enquanto a aba está ativa. A migração não altera mensagens existentes nem decisões de pedido.
