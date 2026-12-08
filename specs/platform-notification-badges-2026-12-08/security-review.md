# Revisão de segurança

- O resumo e o avanço de leitura exigem autenticação e acesso à empresa por `_company_for_request`. O pedido mais recente é selecionado dentro da empresa autorizada.
- O cursor pertence ao par usuário/conversa. A mensagem indicada no POST precisa ser recebida e pertencer à mesma empresa e conversa. O servidor rejeita IDs externos e anteriores ao atendimento humano.
- A linha da conversa é bloqueada durante a atualização do cursor; marcações concorrentes só podem avançá-lo. A restrição única evita duplicar o estado do mesmo usuário.
- A consulta de não lidos filtra empresa, conversa em atendimento humano e mensagens recebidas após a entrada nesse modo. A interface marca apenas o maior ID recebido que carregou quando o chat está visível e no fim.
- O frontend não usa HTML injetado para nomes de contatos e não armazena conteúdo de mensagens no aviso. Não há novo envio de WhatsApp, alteração de autorização comercial ou token.
- Riscos residuais: polling atrasa avisos em até 15 segundos; o popup mostra o pedido mais recente se vários chegarem entre duas consultas, enquanto o badge contabiliza todos. Falhas temporárias de rede mantêm o último estado até a próxima consulta bem-sucedida.
- Migração aditiva, sem exclusão ou reescrita de dados. Se o código for revertido, a tabela de leitura pode permanecer inativa sem afetar mensagens ou pedidos.
