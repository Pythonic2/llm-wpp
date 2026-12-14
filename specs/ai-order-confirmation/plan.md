# Plano

1. Retirar a criação de pedidos da análise de leads e dos atalhos de intenção. Usar o worker de resposta da IA, que serializa a conversa e respeita pausa, habilitação, cobrança e janela do WhatsApp.
2. Validar a associação da IA ao catálogo ativo e à evidência local. Registrar a proposta na mensagem de saída reservada pelo worker. Vincular um aceite válido a uma única criação transacional, com dados originais na ordem e alerta após commit.
3. Adicionar um campo JSON somente leitura no pedido para o registro original da confirmação. Exibir o contexto e os itens sugeridos em Pedidos e usar o editor de conferência atual.
4. Validar o fluxo com Meta e IA simuladas, revisar isolamento e reprocessamento, executar verificações de schema e regressão do backend e do frontend.

A migration adiciona uma coluna com valor padrão persistente no PostgreSQL. O padrão permite que a versão anterior continue inserindo pedidos após uma reversão de imagem. Para recuperar, restaurar os digests anteriores e manter a coluna e as confirmações registradas. Verificar o estado dos workers antes de reativar uma versão anterior, que ainda cria pedidos por intenção.
