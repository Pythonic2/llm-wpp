# Pix mensal manual no Asaas

## Objetivo
Oferecer cartão ou Pix na contratação mensal da primeira empresa, empresa adicional e número adicional. No Pix, cada mês gera uma cobrança que o cliente paga manualmente. Não oferecer Pix Automático.

## Fatos e decisões
- O checkout recorrente atual envia somente `CREDIT_CARD`; o cartão continua com esse fluxo.
- A API de assinaturas do Asaas aceita `billingType=PIX`; cria pagamentos mensais separados. O cliente Asaas exige CPF/CNPJ.
- A chave Pix pertence à conta Asaas, não é parâmetro da assinatura.
- O documento informado será validado e enviado diretamente ao Asaas; o CRM guardará apenas os IDs externos necessários para conciliação.

## Cenários e critérios
1. Ao escolher cartão, a API mantém o checkout recorrente existente. Teste: criação de checkout cartão e regressão.
2. Ao escolher Pix, sem CPF/CNPJ válido, a API rejeita antes de criar cliente ou assinatura. Teste: documento ausente ou inválido.
3. Ao escolher Pix, a API cria cliente e assinatura mensal com `pixAutomaticAuthorizationMode=DISABLED`, mostra a cobrança inicial e cada renovação pendente. Teste: payload e link retornado.
4. Criar assinatura ou receber webhook sem pagamento confirmado não libera acesso. Teste: estado pendente.
5. Só uma cobrança confirmada, de valor, cliente e assinatura correspondentes, libera acesso. Teste: conciliação positiva e divergências.
6. Repetir requisição ou webhook não cria cobrança duplicada nem concede acesso indevido; erros inconclusivos entram em revisão. Teste: idempotência e falhas.
7. Uma renovação Pix não paga respeita a janela de tolerância existente; cancelamento encerra cobranças futuras e mantém período pago. Teste: cobrança vencida e cancelamento.

## Segurança e recuperação
- Nenhum CPF/CNPJ, token ou resposta completa do Asaas em logs. URL de cobrança aceita somente host HTTPS oficial do Asaas.
- Webhook é autenticado e apenas dispara consulta independente à API. Eventos desconhecidos não liberam acesso.
- A migração é aditiva. Reversão de aplicação preserva assinaturas Pix já criadas, mas a versão antiga não as conciliará; portanto, durante rollback, suspender novas compras Pix e acompanhar as cobranças no Asaas até restaurar o serviço.
- Antes de produção: testes, migrations, saúde do Neon/PostgreSQL, backup restaurável, imagens por digest e validação dos containers.
