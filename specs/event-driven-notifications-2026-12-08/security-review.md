# Superfícies e verificações

- O stream usa a sessão existente e verifica vínculo com a empresa no servidor. Não aceita empresa apenas por filtro visual.
- O payload Redis/SSE conterá apenas tipo de alteração e, para mensagens, ID interno da conversa. Dados do cliente são obtidos separadamente via API já autorizada.
- Canal individual de leitura deriva do usuário autenticado, não de parâmetro recebido do navegador.
- Publicação ocorre após commit; rollback não gera evento. Falha de Redis não pode impedir persistência de pedido ou mensagem.
- O fluxo encerra periodicamente para renovar a verificação de acesso. Logout/troca de empresa fecha a conexão no navegador.
- Revisar exposição de eventos por sessão revogada, excesso de conexões e ausência de replay; reconexão busca o estado atual.

## Resultado da revisão

- O endpoint negou requisição anônima e de membro de outra empresa; a sessão autorizada recebeu o stream no servidor ASGI local.
- O fluxo reserializa somente campos permitidos antes de enviar um evento, mesmo se Redis contiver campos extras. O teste rejeita ID de conversa malformado.
- Sem replay no Redis Pub/Sub: a resposta `ready` provoca reconciliação pela API autenticada após inscrição; reconexões têm backoff no navegador.
- A sessão é revalidada em cada reconexão, no máximo após cinco minutos. Até esse limite, uma revogação de vínculo pode continuar recebendo tipos de mudança sem dados de cliente; encurtar o limite aumenta verificações de sessão.
- Cada aba mantém uma conexão ASGI/Redis. Não usa worker WSGI nem consulta PostgreSQL durante heartbeat. Monitorar quantidade de conexões antes de aumentar a escala.
- Falha de publicação é registrada sem payload e não interrompe gravação de pedidos ou mensagens. Eventos perdidos são recuperados no próximo `ready` ou ao refocar a página.
