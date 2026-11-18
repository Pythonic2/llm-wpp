# Falha na criação de checkout de assinatura no Asaas

## Evidências e objetivo

Em 18/11/2026, o fluxo de empresa adicional recebeu HTTP 400 no `POST /v3/checkouts` do Asaas de produção; a API local devolveu HTTP 503 e a mensagem genérica “Não foi possível confirmar a operação no Asaas”. As duas tentativas anteriores receberam HTTP 400 na validação local. A chave, o ambiente e a URL pública estão configurados; a consulta somente leitura do cliente no Asaas retornou HTTP 200 e e-mail compatível. A compra local ficou `review`, sem ID de checkout externo. O log de requisições da conta Asaas confirma HTTP 400 no endpoint de checkout e retorna `invalid_object`: “A criação do checkout está desabilitada. Regularize a situação cadastral.”

A consulta pontual de `GET /myAccount/status` retornou aprovação geral e dados comerciais em análise e dados bancários pendentes. Segundo a [documentação oficial do Asaas](https://central.ajuda.asaas.com/hc/pt-br/articles/54009495673499-Qual-%C3%A9-o-prazo-de-an%C3%A1lise-cadastral-e-dos-documentos-no-Asaas), a conta pode gerar cobranças durante a análise; esse status não prova a causa do HTTP 400. A [referência HTTP do Asaas](https://docs.asaas.com/reference/codigos-http-das-respostas) orienta usar `errors.code` e `errors.description` para identificar a validação rejeitada.

Objetivo: informar o bloqueio cadastral da conta recebedora com segurança, permitir nova tentativa após a regularização no Asaas e garantir que uma rejeição definitiva não deixe a compra bloqueada como possível cobrança ambígua. Nenhum pagamento será confirmado sem Webhook. A habilitação do checkout depende do Asaas e da regularização da conta pelo titular.

## Cenários e critérios de aceitação

1. A API identifica o erro cadastral `invalid_object` e exibe mensagem segura e acionável, sem expor o corpo completo do provedor.
2. A compra em revisão originada por HTTP 400 pode ser retomada com segurança, reaproveitando empresa e idempotência. Uma resposta ambígua de transporte ou servidor permanece bloqueada para conciliação.
3. API e logs expõem somente código seguro da falha e uma referência diagnóstica; credenciais e dados pessoais não aparecem em resposta, logs ou testes.
4. Cadastro inicial, empresa adicional e número adicional usam o mesmo comportamento. Webhook e restrições de acesso continuam válidos.
5. Produção é validada sem criar pagamento real automaticamente; a conclusão externa depende de um checkout iniciado pelo usuário e do retorno do Asaas.

## Progresso de implementação

- `AsaasClient` distingue HTTP 400 definitivo de falha ambígua e registra apenas operação, status e código filtrado do provedor, sem corpo da resposta.
- Após uma rejeição definitiva, o checkout local permanece recuperável e a próxima tentativa reutiliza a empresa/conta. Falhas de rede ou respostas ambíguas continuam em `review`.
- Os testes cobrem retry com a mesma chave, retry com nova chave, cadastro inicial, número adicional, mensagem do bloqueio cadastral e falha ambígua. A suíte final passou: 165 aprovados, 1 ignorado e 1 teste legado dependente de PostgreSQL excluído do ambiente SQLite. A suíte de cobrança passou com 27 testes. `manage.py check` passou localmente e na imagem de produção.
- O erro específico foi identificado no painel do Asaas: o checkout está desabilitado pela situação cadastral da conta recebedora. Não há campo do payload a corrigir. O usuário autorizou explicitamente reabrir somente a tentativa de empresa adicional que ficou em `review`, após esta correção.
- A correção do código não pode habilitar o recurso no Asaas. O titular precisa resolver a pendência indicada no painel, em especial os dados bancários ainda `PENDING`, e aguardar a liberação do checkout pelo provedor.

## Resultado da publicação e da reabertura autorizada

- Imagem `llm-wpp:pi-billing-block-20261118` construída sobre `llm-wpp:pi-admin-perms-20261118` e publicada em backend, worker e agendador. O Compose foi comparado: apenas a imagem backend mudou. A definição do Portainer foi sincronizada e conferida por hash.
- Após a inicialização, Admin e `/companies/new` responderam HTTP 200; Celery respondeu `pong`; os três serviços permaneceram em execução sem reinicializações.
- No container em produção, uma resposta Asaas simulada foi mapeada para a mensagem segura de regularização; a consulta local confirmou exatamente um checkout recuperável. Nenhum POST real foi enviado ao Asaas nessa validação.
- Uma única tentativa de empresa adicional em `review` foi selecionada por critérios estritos: ambiente produção, sem ID de checkout, sem assinatura, sem pagamento, sem evento de cobrança e com empresa pendente. O estado anterior foi salvo em `/home/pi/llm-wpp-billing-block-20261118/private-backup/checkout-before.json` com permissão 0600. Após a autorização específica do usuário, somente esse registro passou para `pending` e teve `checkout_started_at` limpo. Nenhum pagamento ou checkout foi criado pelo procedimento.
- Rollback de código: usar `/home/pi/llm-wpp-billing-block-20261118/backend-stack/docker-compose.previous.yml` com imagem `llm-wpp:pi-admin-perms-20261118` e recriar os três serviços. Reverter o registro de cobrança exige conferir se o usuário não iniciou uma nova tentativa desde a reabertura; o backup preserva os valores anteriores.
- A geração de links continua bloqueada pelo Asaas enquanto a situação cadastral da conta recebedora não for regularizada. A aplicação agora informa o bloqueio específico e permite repetir a mesma tentativa após a liberação.

## Plano e matriz de testes

| Risco | Verificação | Recuperação |
| --- | --- | --- |
| Bloqueio cadastral oculto | Teste com resposta 400 `invalid_object` e mensagem segura | Restaurar imagem anterior |
| Cobrança duplicada | Teste de resposta ambígua, idempotência e estado `review` | Conciliação manual pelo `externalReference`/Webhook |
| Compra travada após validação definitiva | Teste de retry do mesmo checkout após 400, sem criar nova empresa | Restaurar imagem anterior e revisar registro |
| Dados sensíveis nos diagnósticos | Teste de ausência de chave, CPF e e-mail nas respostas/logs | Remover diagnóstico e rotacionar credencial se exposta |
| Regressão de acesso ou cobrança | Suíte de onboarding, segurança e `manage.py check` | Rollback de imagem/Compose |

## Publicação

O usuário autorizou anteriormente deploy no Raspberry. Preparar imagem e validar antes de substituir os serviços. Não enviar requisição de criação de checkout na conta de produção como teste. Não executar migrations sem necessidade. O frontend só será alterado se o contrato da API mudar.
