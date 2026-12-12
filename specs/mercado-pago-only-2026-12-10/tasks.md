# Matriz de execução

| Área | Positivo | Falha / abuso |
| --- | --- | --- |
| Escopo | Mercado Pago visível e configurável | Asaas comercial oculto e recusado na API |
| Permissões | Admin conecta conta da empresa | Outro usuário/empresa não acessa credencial |
| Pedido | Checkout MP sandbox com valor aprovado | Asaas, valor divergente e envio duplicado recusados |
| Webhook | Pagamento validado e venda única | Assinatura, conta, valor e método divergentes; repetição |
| Publicação | Neon, backup, migrations, testes e digest conferidos | Condição essencial ausente bloqueia deploy |

- [x] Implementação e testes locais.
- [x] Consulta da conta e criação de preferências Pix e cartão em sandbox com credenciais em arquivo privado.
- [ ] Pagamento de teste, webhook real, duplicação, estorno e confirmação WhatsApp.
- [x] Ensaio de migrations em cópia histórica.
- [ ] Revisão de segurança e publicação por digest, condicionada aos gates.
