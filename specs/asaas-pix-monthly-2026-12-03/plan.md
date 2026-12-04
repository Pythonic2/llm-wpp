# Plano

1. Adicionar método de pagamento e ID do cliente Asaas à tentativa de compra, com migration aditiva.
2. Implementar provisionamento Pix idempotente e conciliação por assinatura, cliente e cobrança confirmada; manter cartão.
3. Expor a cobrança pendente ao comprador e a próxima mensalidade nas assinaturas; adicionar escolha Pix/cartão e CPF/CNPJ no frontend.
4. Testar entrada, idempotência, pagamento, webhook, renovação, cancelamento e isolamento; revisar segurança e diff.
5. Conferir banco, migrations e backup, publicar imagens, fixar digests nas duas stacks e validar produção. Parar se um requisito essencial falhar.
