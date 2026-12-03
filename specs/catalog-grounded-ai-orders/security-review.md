# Revisão de segurança e compatibilidade

- **Isolamento:** cada item é buscado e relido com bloqueio pela empresa e unidade ativa da conversa; itens de outros tenants, outras unidades e inativos não autorizam pedido. Os testes cobrem esses casos.
- **Saída da IA:** nome, preço e total propostos não são fonte de autoridade. O nome final vem de `CatalogItem`, e preço/total ficam vazios. O nome também deve constar na mensagem recebida que originou o pedido. Uma lista parcialmente válida é rejeitada inteira.
- **Idempotência e concorrência:** continuam a regra de no máximo um pedido pendente por conversa, a exigência de mensagem nova após decisão e a constraint única `(conversation, source_message)`; o item e a unidade são bloqueados durante a gravação.
- **Mensagens automáticas:** pedido inválido não chama `notify_pending_order`; a resposta conversacional ao cliente não muda. Pedidos válidos continuam pendentes de aprovação humana antes de confirmação.
- **Compatibilidade:** nenhum schema novo, endpoint novo ou alteração em pedidos históricos. O JSON de itens adiciona `catalog_item_id` e preserva `name` e `quantity`; preço e total deixam de usar valores gerados pela IA.
- **Limitação deliberada:** apelidos, abreviações e paráfrases que não sejam o nome cadastrado normalizado não criam pedido automático. O atendimento segue funcionando; um humano pode revisar a conversa ou cadastrar o nome adequado no catálogo.

Verificações locais: 23 testes focados e 205 testes totais passaram em PostgreSQL/pgvector temporário; `manage.py check`, `makemigrations --check --dry-run` e `git diff --check` passaram. Seis warnings preexistentes de transição do Django 6 foram observados na suíte completa.
