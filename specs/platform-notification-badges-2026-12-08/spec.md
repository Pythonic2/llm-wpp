# Avisos de pedidos e mensagens não lidas

## Objetivo e atores

Usuários da empresa devem perceber novos pedidos pendentes e mensagens recebidas durante atendimento humano, em qualquer página da plataforma.

## Fatos e decisões

- O painel já expõe `orders_needing_attention`, que inclui falhas de aviso ao cliente e não representa apenas pedidos aguardando aprovação.
- A caixa de entrada faz polling de conversas e mensagens; não existe cursor de leitura por usuário.
- O menu é renderizado no `AppShell`, comum às páginas. Usar polling de um resumo leve a cada 15 segundos; não há infraestrutura de push em tempo real.
- Leitura será individual por usuário. Conversas com IA ativa ou encerradas não entram no badge de mensagens não lidas.

## Cenários e critérios

1. Dado pedido aguardando aprovação na empresa ativa, o menu Pedidos mostra o total exato. Aprovação ou rejeição remove o pedido do contador no próximo ciclo.
2. Dado novo pedido após o primeiro carregamento da empresa, mostrar aviso temporário com nome do contato e link para Pedidos. Avisos antigos não aparecem ao entrar ou trocar de empresa. O aviso some automaticamente e pode ser fechado.
3. Dada mensagem recebida após a entrada da conversa em atendimento humano, mostrar contagem no menu Caixa de entrada e na linha da conversa para cada usuário que ainda não a visualizou.
4. Ao abrir a conversa e carregar a mensagem recebida visível, marcar como lida apenas até o ID visto. Mensagem que chega depois continua não lida até ser exibida. O estado de um usuário não altera o de outro.
5. Somente usuário autenticado com acesso à empresa pode consultar o resumo ou marcar leitura; IDs de outras empresas e mensagens enviadas não são aceitos.
6. Sem alteração de confirmação, cobrança, envio de WhatsApp ou permissões de decisão de pedido.

## Verificação

- API: isolamento de empresa, contagens por usuário e apenas atendimento humano, marcação monotônica, IDs inválidos e pedidos pendentes.
- UI: badge, aviso novo e transitório, ausência de popup histórico, marcação ao visualizar, atualização após decisão, build/lint/testes.
- Migração aditiva para cursor de leitura; rollback de aplicação usa os endpoints antigos, e a tabela pode permanecer sem impacto.
