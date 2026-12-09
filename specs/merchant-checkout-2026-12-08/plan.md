# Plano de implementação

1. Persistir integrações da empresa e condições de pagamento do pedido; criptografar credenciais e adicionar isolamento.
2. Evoluir editor e API de itens para múltiplas linhas com evidência real, cálculo monetário e conferência humana.
3. Implementar adaptadores isolados de Mercado Pago e Asaas, OAuth/configuração, criação idempotente e conciliação.
4. Criar ação única de envio, checkout público, histórico, webhooks verificados e registro em `Sale`, `SaleLine`, `SalePayment`.
5. Integrar interface de configuração, pedidos, checkout e indicadores existentes.
6. Testar permissões, duplicidade, valor divergente, falhas de rede/WhatsApp, status desconhecidos, ambientes, financeiro e regressão. Revisar segurança e preparar checklist de deploy sem executar cobrança real.
