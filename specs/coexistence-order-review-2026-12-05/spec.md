# Coexistência operacional e revisão humana do pedido

## Objetivo

Mostrar a conexão WhatsApp coexistente como configurada quando número ativo e credencial de Cloud API estão presentes, mesmo que o histórico ainda esteja em sincronização. Reservar métricas de uso de IA a superusuários ou administradores do sistema (`is_staff`). Preparar pedidos diretos de serviço como pendências sem escolher um item ambíguo; o administrador da empresa associa um item ativo da unidade antes de aprovar.

## Cenários e critérios

1. Coexistência ativa com token e estado `syncing` aparece como Cloud API configurada, com aviso separado de histórico pendente. Número inativo, desconectado ou sem token não aparece como configurado. Não alterar estado de sincronização no banco sem confirmação da Meta.
2. Usuário comum, inclusive proprietário da empresa, não vê nem obtém métricas de custo. Superusuário e `is_staff` com acesso administrativo à empresa podem vê-las. O sinal de privilégio é emitido somente na sessão.
3. Solicitação direta de serviço com ao menos um serviço ativo compatível na unidade cria no máximo um pedido pendente, mesmo quando há mais de um item possível. Nenhum item, preço ou quantidade é inventado no pedido determinístico.
4. Um administrador/proprietário escolhe um item ativo da mesma empresa e unidade em um pedido pendente de até um item. A API rejeita item externo/inativo, agente, pedido decidido e pedido com vários itens. Pedido sem item não pode ser aprovado; rejeição continua disponível.
5. A associação não envia mensagem ao cliente. A aprovação mantém o fluxo atual de decisão e comunicação, com checagens de janela e idempotência.

## Plano e validação

- Corrigir o estado agregado de integração e a descrição do frontend; preservar estado bruto de histórico.
- Estender a permissão de métricas para `is_staff`, com testes de sessão, API e UI.
- Ajustar fallback de serviço, criar PATCH de item do pedido com validação em transação e adicionar seleção pesquisável no frontend.
- Testar isolamento, permissões, duplicação, catálogo ambíguo, decisão sem item, regressões de mensagens e aprovação. Antes do deploy: banco, migrations, backup, digests ARM64, Compose e recuperação; depois: containers, API e interface.
