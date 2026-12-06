# Revisão de segurança

- O novo caminho de pedido lê apenas a mensagem de texto mais recente da mesma conversa e empresa, com menos de 24 horas. Exige solicitação direta no início da mensagem, sem negação, e um único serviço ativo compatível na unidade. Perguntas de preço, relato de terceiros, produto, catálogo inativo/ambíguo e outra unidade foram testados como negativos.
- A conversa é bloqueada em transação antes da decisão. Pedido pendente, mensagem de origem repetida e pedido já decidido sem solicitação posterior não criam duplicata. O aviso ao administrador é agendado só após commit e continua sujeito à preferência e ao número validados no servidor.
- A sugestão é `awaiting_approval`, sem preço ou quantidade presumidos. Nenhuma confirmação de contratação é enviada ao cliente sem decisão humana.
- Risco residual: linguagem natural pode ter intenção ambígua, e um termo inicial de serviço pode cobrir variações do serviço. O caminho restringe a um único serviço ativo e deixa a decisão com um humano; casos ambíguos continuam sem pedido automático e precisam de revisão na conversa.
- O formulário de alertas usa as permissões existentes de administrador/proprietário da empresa. A mudança visual não amplia acesso à API nem altera credenciais ou preferências existentes.
