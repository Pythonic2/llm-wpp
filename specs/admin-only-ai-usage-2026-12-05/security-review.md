# Revisão de segurança

- Ativo protegido: métricas de chamadas, tokens, finalidade e custo estimado de IA por empresa. O cliente web não é limite de confiança; a view `AIUsageSummaryView` exige `is_superuser` no servidor após verificar o acesso à empresa.
- Contas `admin` e `owner` da empresa recebem HTTP 403; conta de outra empresa recebe HTTP 404. O superusuário recebe apenas eventos da empresa solicitada. Testado em `tests/test_api.py`.
- O sinal `is_superuser` é enviado apenas nas respostas de sessão. Serializações de usuários em equipe, pedidos e outros recursos continuam sem esse campo.
- O checklist recebe somente `has_ai_preview`, calculado por existência de evento da empresa; não contém chamadas, tokens, finalidade ou custo. A interface comum não consulta `ai/usage/`.
- Risco residual operacional: durante a publicação em duas imagens, o frontend antigo poderá exibir temporariamente um erro 403 no cartão após a atualização do backend. Publicar o frontend em seguida e verificar ambos os digests.
