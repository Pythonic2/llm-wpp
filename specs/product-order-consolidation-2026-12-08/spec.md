# Consolidação de pedido de produto e alerta de lead

## Problema e fatos

Uma compra explícita pode vir em uma mensagem e a escolha do modelo, pagamento e personalização em mensagens posteriores. O fluxo atual exige o nome exato do item do catálogo na mensagem inicial; por isso não cria pedido. O alerta de lead quente usa um resumo variável para deduplicar e pode ser reenviado a cada atualização.

## Regras e cenários

1. Dada uma solicitação explícita de compra de um produto identificável na mensagem inicial, quando o cliente acrescentar uma escolha ou detalhe em mensagem posterior, então criar um único pedido pendente, associado à solicitação inicial e sem preço ou item presumido. Uma resposta curta "Sim" também basta quando responde diretamente à oferta de encaminhar essa solicitação à equipe comercial. O item pode ser associado depois pela equipe, inclusive quando o catálogo ainda não o contém.
2. Dado pedido pendente com origem válida, quando o cliente acrescentar informações, então atualizar as observações factuais e o resumo comercial do pedido sem criar outro pedido nem enviar outro alerta de pedido.
3. Dado pedido já decidido, mensagem antiga, cotação, negação ou solicitação sem produto identificável, então não criar novo pedido por esse fluxo. O fallback não seleciona produto do catálogo.
4. Dado lead quente já avisado, novas análises ou detalhes não enviam outro alerta. Uma nova transição para quente após deixar esse estado pode enviar novo alerta.
5. Pedido permanece sujeito à associação de item ativo e aprovação humana. A IA não confirma pagamento, preço ou pedido ao cliente.

## Verificação e segurança

- Testes de conversa em etapas, reanálise, atualização dos detalhes, isolamento de empresa, ausência de produto identificável e deduplicação dos alertas.
- Conferir idempotência por mensagem de origem, escopo por empresa, janela de mensagens recentes e integridade da aprovação humana.
- Este fluxo não exige migração própria. A publicação conjunta exige backup validado, migração aditiva do cursor de leitura e verificação do pedido pendente antes de qualquer decisão humana. Conteúdo de cliente permanece no banco da empresa e não entra em logs.
