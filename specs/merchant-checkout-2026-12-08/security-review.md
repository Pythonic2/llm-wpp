# Revisão de segurança da implementação local

- A criação de cobrança é uma operação externa irreversível: persistir tentativa antes da chamada; diante de timeout, conciliar pelo provedor antes de qualquer repetição.
- A consulta pública usa token independente do ID do pedido, sem dados pessoais desnecessários e sem endpoints de mutação.
- Validar webhook por segredo e buscar a cobrança no provedor; o corpo recebido sozinho não autoriza venda.
- Não reutilizar chave Asaas de assinatura Gest Tech para empresas. Não enviar credenciais para frontend, IA, logs, eventos SSE ou mensagens.
- Assinatura Meta e janela de 24h devem ser respeitadas. Resposta incerta não dispara reenvio automático.
- Chaves por empresa devem ter criptografia em repouso e rotação planejada; teste de conexão jamais deve expor o token.
- Conferência humana e cálculos no servidor impedem que valores sugeridos pela IA sejam aprovados sem validação.

## Verificações realizadas

- Credenciais de cada empresa são cifradas com uma chave do serviço separada da integração de assinatura; respostas administrativas expõem somente sufixo mascarado, sem chave de assinatura Gest Tech e sem acesso a transferências ou saques.
- `Order`, `MerchantCheckout`, `Sale` e webhooks são vinculados à empresa; imagem pública exige o token do pedido e associação explícita do item ao pedido.
- Pedido guarda trecho literal e identificador de mensagem recebida; associação, quantidade, preço e revisão humana são validados no servidor. Alterações após aprovação são bloqueadas.
- Criação de checkout persiste estado `creating` antes da chamada externa; resposta incerta fica em `review`, impedindo nova cobrança automática. Reenvio usa o mesmo checkout e chave distinta apenas para a nova mensagem, após intervalo mínimo.
- Webhook Asaas exige token dedicado da empresa; Mercado Pago exige HMAC e timestamp recentes. Ambos consultam o provedor com a credencial daquela empresa e conferem conta, referência, método e valor antes de criar venda.
- `Sale`/`SalePayment` usam chaves idempotentes; venda manual preexistente impede conciliação automática. Reembolso integral cancela a venda e marca checkout reembolsado; reembolso parcial é lançado no caixa.
- Alerta de lead quente aguarda 90 segundos sem nova mensagem e usa uma reivindicação atômica da conversa antes do envio. A confirmação do alerta não é apagada quando a classificação do lead oscila.
- Contas de produção podem ser conectadas com `MERCHANT_CONNECTIONS_ALLOW_PRODUCTION=true`, mas cobranças reais permanecem desabilitadas com `MERCHANT_PAYMENTS_ALLOW_PRODUCTION=false`. Nenhum teste efetuou pagamento real.

## Limitações e condições de liberação

- Sem credenciais de sandbox dos dois provedores, não houve teste de ponta a ponta com APIs externas. Confirmar formatos de resposta de checkout, OAuth, webhook, cancelamento e parcelamento nos sandboxes antes de habilitar cobrança real.
- Um timeout após a criação no provedor exige conciliação por operador; a interface bloqueia repetição para preservar a garantia contra cobrança duplicada. Criar procedimento de suporte com consulta da referência externa.
- Se o envio do alerta de lead quente falhar depois de a tentativa ser registrada, o marcador `pending` permanece para evitar aviso duplicado. A equipe deve conferir o WhatsApp e liberar uma nova tentativa apenas após confirmação do resultado.
- O WhatsApp envia texto livre apenas durante a janela de atendimento de 24 horas. Fora dela, a interface bloqueia o envio; enviar template aprovado com link dinâmico exige configuração específica da Meta e não foi automatizado.
- A contestação de pagamento coloca o checkout em `review` e retorna erro de processamento ao webhook até haver conciliação manual; não transforma contestação em reembolso confirmado.
- A escolha de método no checkout Mercado Pago ainda depende dos meios habilitados na conta vendedora. Um pagamento confirmado com método divergente fica em `review` para conciliação humana, sem criar venda. Verificar em sandbox que Pix/cartão e parcelamento aparecem conforme a configuração aprovada.
- Antes de qualquer publicação: validar migration 0039–0041 em base de ensaio, backup recuperável, saúde do Neon/PostgreSQL, digests das imagens e caminho de recuperação. Não houve push, deploy ou alteração de credenciais neste trabalho.
