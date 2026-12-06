# Pedido de serviço e descoberta dos alertas

## Contexto e objetivo

Na empresa mostrada pelo usuário, há um único serviço ativo de higienização e mensagens recentes com solicitação direta; nenhuma gerou pedido. O filtro atual exige verbos como “contratar” e o nome completo do catálogo. A configuração do número receptor existe, mas está abaixo de vários cartões e o atalho em Pedidos aparece só quando os avisos estão desligados.

## Critérios de aceitação

1. O cartão de alertas aparece no início de Configurações, com rótulo explícito para o número receptor, opções separadas para leads quentes e pedidos, e salvamento claro. Pedidos mantém um atalho visível para essa configuração, mesmo quando os avisos já estão ligados.
2. Uma solicitação direta de serviço, como “Quero uma higienização”, gera no máximo um pedido aguardando aprovação quando há exatamente um serviço ativo e compatível na unidade da conversa. O serviço pode ser identificado por seu termo inicial único sem exigir que o cliente escreva todo o nome do catálogo.
3. Perguntas de preço, negações, catálogo ambíguo, item inativo, produto e pedido antigo ou já pendente não geram novo pedido. Quantidade e preço não são inventados; o pedido exige revisão humana.
4. O fluxo conserva isolamento por empresa/unidade, restrição única por mensagem de origem, e as preferências de notificação já existentes.

## Plano e testes

- Criar reconhecimento determinístico conservador de solicitação direta de serviço e chamar essa verificação ao fim da análise. Reusar o bloqueio transacional da conversa, impedir duplicatas e notificar apenas após commit.
- Testar pedido direto, repetição, ambiguidade, negação e cotação; executar regressão de análise e notificações.
- Mover o formulário de alertas para o topo de Configurações, tornar o atalho de Pedidos permanente e testar navegação e salvamento.
- Antes de publicar: banco, migrations, backup recuperável, digests ARM64, Compose e recuperação. Após publicar: containers, HTTP e verificação read-only do estado do pedido.
