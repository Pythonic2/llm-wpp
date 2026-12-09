# Entrada de credenciais de produção por empresa

## Objetivo

Permitir que um administrador da empresa configure sua própria conta Asaas ou Mercado Pago em Configurações > Integrações de pagamento, sem expor tokens após o cadastro e sem usar credenciais das assinaturas Gest Tech.

## Cenários e critérios de aceitação

1. Asaas: selecionar Produção, informar chave da conta, validar no endpoint do provedor e criar webhook autenticado. Só mostrar estado conectado depois de ambos serem confirmados.
2. Mercado Pago: manter OAuth e oferecer conexão manual com Access Token e chave secreta de Webhooks da mesma aplicação. Validar a conta pelo provedor, guardar ambos cifrados e exibir apenas o sufixo do token.
3. Para webhook manual Mercado Pago, validar a assinatura com a chave da conta vinculada antes de consultar a cobrança. O corpo da notificação não determina sozinho empresa nem venda.
4. Permitir conexão de produção apenas com `MERCHANT_CONNECTIONS_ALLOW_PRODUCTION=true`; manter criação de cobranças separadamente bloqueada enquanto `MERCHANT_PAYMENTS_ALLOW_PRODUCTION=false`. Rejeitar token de teste com prefixo `TEST-` em Produção; o prefixo `APP_USR` não diferencia de forma confiável os ambientes, então orientar a conferir o seletor do painel oficial.
5. Preservar isolamento entre empresas e impedir troca de conta enquanto houver checkout registrado. Não enviar credenciais à IA, ao frontend após o envio, aos logs ou aos eventos de atualização.
6. A configuração manual do Mercado Pago exibe URL do webhook, evento Pagamentos e instruções para obter a chave secreta. O usuário pode desconectar apenas antes de existir checkout.

## Matriz de testes

| Cenário | Resultado esperado |
| --- | --- |
| Produção bloqueada | Nenhuma chamada ao provedor |
| Token e segredo válidos, conta própria | Conexão vinculada à empresa; resposta mascarada |
| Conta conectada com cobranças reais bloqueadas | Teste da conta permitido; nenhuma cobrança ou checkout criado |
| Assinatura de outra aplicação | HTTP 403 sem consulta financeira |
| Assinatura válida e conta correspondente | Consulta autenticada e conciliação normal |
| Checkout já existente | Reconexão e desconexão bloqueadas |

## Referências

- [Mercado Pago: credenciais de teste e produção](https://www.mercadopago.com.br/developers/pt/docs/checkout-api-orders/resources/credentials).
- [Mercado Pago: configuração e chave secreta de Webhooks](https://www.mercadopago.com.br/developers/pt/docs/checkout-pro-preferences/payment-notifications).
- [Asaas: chaves de API dos dois ambientes](https://docs.asaas.com/docs/chaves-de-api).

## Liberação

Publicar somente após verificar acesso confiável ao host, saúde do Neon/PostgreSQL, backup recuperável, migrations, testes, digests e configuração persistente da chave Fernet. Credenciais dos clientes devem ser cadastradas pelos próprios administradores após a publicação. Não colocar tokens de clientes no Compose ou em arquivos versionados.
