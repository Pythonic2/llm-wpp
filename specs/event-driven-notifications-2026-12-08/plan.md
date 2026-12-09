# Plano técnico

1. Publicar somente tipos de mudança em canais Redis por empresa; leitura individual em canal por usuário. Publicar após commit e tolerar indisponibilidade do broker.
2. Expor SSE autenticado pelo mesmo Django SessionAuthentication, servido por Uvicorn ASGI em processo separado. Resposta sem buffering e com heartbeat; reconectar exige nova autorização.
3. Usar um EventSource por empresa ativa no AppShell. Na abertura e em eventos, invalidar as consultas necessárias. Fechar no logout/troca de empresa e usar backoff em falhas.
4. Remover intervalos de consultas de notificações, pedidos, lista/detalhe de conversas e mensagens. Manter atualização pontual do envio incerto até desfecho.
5. Validar isolamento, ausência de PII no evento, contadores, desempenho e falhas. Conferir imagem ARM64, saúde, backup e Compose anterior antes de publicar.

## Alternativas avaliadas

- SSE direto no Gunicorn síncrono: mantém um worker ocupado por cliente conectado; rejeitado por capacidade.
- WebSocket/Channels: exige protocolo bidirecional e infraestrutura maior para uma necessidade unidirecional; não agrega valor neste escopo.
- Polling mais lento: reduz carga, mas ainda faz consultas sem mudanças e não atende ao pedido.

## Recuperação

Os endpoints HTTP permanecem disponíveis. Reverter backend/frontend para os digests e Compose anteriores restaura o comportamento anterior; não há migração de banco. O serviço ASGI pode ser removido sem alterar pedidos, mensagens ou sessões.
