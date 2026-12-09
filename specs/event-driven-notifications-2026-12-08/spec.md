# Atualizações por evento na plataforma

## Problema e objetivo

Os contadores de pedidos e mensagens e as listas de atendimento consultam o banco a cada 5–15 segundos, mesmo sem alterações. Substituir esse ciclo por uma conexão Server-Sent Events (SSE) autenticada. React Query consulta os dados ao abrir a tela e quando recebe um evento pertinente.

## Fatos e decisões

- O backend principal usa Django sob Gunicorn WSGI; o frontend usa React Query, sessão por cookie e Nginx.
- Redis já atende Celery e cache. O fluxo de eventos usará Redis Pub/Sub com payload sem conteúdo de cliente. A consulta HTTP autenticada continua sendo a fonte dos dados.
- Um serviço ASGI separado no mesmo stack atenderá somente o fluxo SSE, preservando o servidor WSGI dos endpoints de compra e mensagens.
- O stream dura no máximo cinco minutos antes de reconectar e revalidar sessão e vínculo com a empresa. Heartbeats não consultam o banco.
- Eventos perdidos durante desconexão são recuperados por uma consulta ao reconectar. Não haverá timer de consulta de dados em operação normal.

## Cenários e critérios de aceitação

1. Dado usuário autenticado e membro da empresa, quando um pedido é criado ou decidido, o stream da empresa avisa a interface; contador, popup de pedido novo e lista de pedidos refletem o estado após uma consulta disparada pelo evento.
2. Quando chega ou muda uma mensagem, a caixa de entrada e a conversa aberta atualizam por evento; mensagens recebidas em atendimento humano atualizam o contador de não lidas.
3. Quando um usuário marca mensagem como lida, apenas suas sessões recebem a invalidação do cursor de leitura. Outro usuário conserva sua contagem.
4. Um usuário sem acesso à empresa não abre o stream; eventos não incluem nome, telefone, texto, preço, token nem identificador de sessão.
5. Se Redis ou a conexão cair, operações de pedido/mensagem continuam. Ao reconectar, a interface consulta o estado atual e corrige eventuais eventos perdidos.
6. Nenhuma consulta periódica de notificações, pedidos ou conversas durante conexão saudável. Polling curto de tentativa de envio incerta pode permanecer até resolução, por ser uma operação específica em andamento.

## Verificação

- Testes de permissão por empresa, formato sem dados pessoais, publicação após commit, recuperação de conexão e invalidações na interface.
- Testes frontend, backend e configuração Nginx/Compose; teste de stream em ASGI e verificação de que Gunicorn WSGI permanece no serviço principal.
- Revisar queda de Redis, reconexão, múltiplas abas, troca de empresa, logout e concorrência.
