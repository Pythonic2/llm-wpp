# Confirmação de pedidos no WhatsApp

O cliente informa o produto ou serviço. A IA propõe os itens do catálogo da unidade, e o atendimento pergunta se pode encaminhar aquele pedido para a equipe. Uma resposta afirmativa ao envio dessa pergunta cria um pedido aguardando aprovação. A equipe pode corrigir itens e condições antes da decisão humana.

## Escopo

O fluxo é aplicado a pedidos criados pela IA no WhatsApp. Pedidos existentes, vendas do catálogo público, decisão humana, regras de pagamento e checkout seguem seus fluxos existentes.

## Matriz de aceitação

| Cenário | Resultado esperado | Verificação |
| --- | --- | --- |
| Intenção concreta com associação ao catálogo | A pergunta lista os itens propostos e avisa que a equipe vai revisar. O envio da pergunta ainda não cria pedido nem dispara alerta de pedido. | Worker com Meta e modelo simulados |
| Interesse, cotação, pedido indefinido ou sugestão sem evidência válida | Atendimento pede ou responde informações pelo fluxo normal. Nenhum pedido é criado. | Worker e análise comercial |
| Cliente confirma a pergunta enviada na mesma conversa e dentro da janela | Um pedido pendente guarda a solicitação, a pergunta, o aceite e os itens originais. O alerta é agendado após a transação. | Worker, reprocessamento e API |
| Resposta vaga, negativa, correção, pergunta não enviada, referência a outra mensagem ou aceite vencido | Nenhum pedido é criado a partir da pergunta antiga. Uma correção com intenção de compra e item associado pode originar outra pergunta. | Worker e status da Meta |
| Outra empresa, unidade, item inativo ou decisão concorrente | Validação de escopo no servidor. Nenhum pedido incorreto ou duplicado. | Worker, constraints e API |
| Revisão humana | O usuário autorizado pode trocar o produto/serviço e salvar a conferência. A evidência e os itens originalmente propostos continuam visíveis. Preço, aprovação e checkout dependem do fluxo humano. | API e interface |
| Pedidos já existentes | A API mantém compatibilidade. Quando disponível, a tela usa a evidência e observações históricas. | API e interface |

A IA recebe catálogo limitado aos itens com evidência textual na conversa recente. A pergunta usa os nomes validados pelo servidor, sem preços ou garantias. Apenas um aceite direto à pergunta rastreada é elegível, durante a janela de 24 horas. Uma mensagem intermediária invalida o aceite isolado àquela pergunta. Uma desistência ou correção já recebida quando o aceite for processado também impede a criação a partir da pergunta anterior. O sistema usa as restrições de conversa e origem para preservar a política atual de um pedido pendente por conversa.
