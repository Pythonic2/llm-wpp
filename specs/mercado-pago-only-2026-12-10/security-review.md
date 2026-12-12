# Revisão de segurança — recorte Mercado Pago

## Superfícies e verificações

- A flag `MERCHANT_ASAAS_ENABLED` é falsa por padrão. A API oculta integrações comerciais Asaas, recusa cadastro/ações e rejeita novos pedidos e checkouts Asaas. Webhook e consulta de registros históricos permanecem para conciliação. A assinatura Gest Tech no Asaas usa outro fluxo e não foi alterada.
- A configuração manual Mercado Pago exige administrador da empresa, guarda Access Token e segredo de webhook cifrados por empresa e não devolve os valores na resposta. Testes existentes cobrem isolamento e segredo mascarado.
- A validação da identidade exige `test_user` em `tags` e e-mail de conta de teste para ambiente sandbox. Uma identidade com qualquer um desses indicadores é recusada como produção. Isso fecha o caso de token produtivo rotulado como sandbox; se o provedor mudar esses campos, a conexão de teste falha fechada.
- O webhook Mercado Pago existente exige HMAC com a chave da conta, timestamp recente, consulta autenticada do pagamento e correspondência de conta, referência, valor e método antes de registrar venda. Testes cobrem assinatura inválida, divergências e idempotência. Nenhuma alteração foi feita nesse processamento.
- O par de sandbox autorizado foi armazenado apenas no Raspberry, em arquivo privado com modo `0600`, fora do Git e do Compose. Como foi informado nesta conversa, deve ser revogado após a validação.

## Limite para liberação

As preferências Pix e cartão foram criadas em conta de teste com HTTP 201, sem pagamento. Ainda faltam compra com conta Comprador de teste, entrega do webhook real, evento duplicado/estorno e confirmação no CRM/WhatsApp. Cobranças de produção permanecem bloqueadas. Não fixar novos digests antes desse gate ou de decisão explícita de reduzir o escopo a cadastro de credenciais sem checkout.
