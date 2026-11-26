# Deduplicação de pedidos extraídos pela IA

## Problema e atores

A análise comercial considera a conversa inteira. Ao receber outra mensagem, pode identificar novamente uma solicitação antiga e criar outro pedido, porque hoje associa o resultado à última mensagem recebida. O cliente pode fazer pedidos distintos na mesma conversa; a equipe precisa revisar cada solicitação real uma vez.

## Regras

- A IA deve indicar o ID da mensagem recebida que contém a solicitação concreta do pedido.
- O backend só cria pedido se o ID corresponder a uma mensagem recebida da mesma conversa e empresa. Resultado sem evidência válida não cria pedido.
- A unicidade existente por conversa e mensagem de origem impede repetição após novas análises, inclusive quando o pedido anterior foi rejeitado.
- Solicitações concretas em mensagens diferentes podem gerar pedidos diferentes. Nenhum pedido existente será apagado ou alterado.

## Cenários e critérios de aceitação

1. Dada uma solicitação já registrada, quando a IA a identificar de novo após mensagem posterior, então permanece um único pedido para a mensagem original.
2. Dadas duas solicitações distintas em mensagens diferentes, quando a IA identificar cada uma, então ambas podem ser registradas.
3. Dado um ID ausente, inválido ou de outra conversa/empresa, quando a análise rodar, então nenhum pedido é criado.
4. Dado um pedido rejeitado, quando a mesma solicitação for analisada novamente, então ele não reaparece como novo pedido.

## Risco e verificação

Alto risco por gerar registros comerciais. Testes de regressão com análises repetidas, pedidos legítimos separados e ID cruzado; validação do prompt e da entrada; inspeção do diff e do escopo por empresa. Sem migração, envio de WhatsApp, alteração de dados reais ou deploy nesta mudança.
