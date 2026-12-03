# Pedidos da IA vinculados ao catálogo

## Problema e evidência

A análise comercial pode registrar um `Order` com itens sugeridos pela IA sem conferir `CatalogItem`. Na empresa dos pedidos relatados em 03/12/2026, o catálogo estruturado tinha zero itens, mas cinco pedidos foram criados em 28/11. A resposta conversacional ao cliente pode estar correta enquanto a análise separada ainda produz um pedido indevido.

## Regra

- Um pedido preparado pela IA só é registrado se **todos** os itens corresponderem de forma inequívoca a produtos ou serviços ativos (`CatalogItem`) da mesma empresa e unidade ativa da conversa.
- O nome de cada item sugerido deve corresponder ao nome cadastrado após normalizar caixa, acentos, pontuação e espaços. A mensagem de origem do cliente também deve mencionar esse nome. Correspondência parcial, ambígua ou ausente bloqueia o pedido inteiro.
- O backend grava nome e ID do item do catálogo, sem confiar no nome ou preço gerado pela IA. O preço e total permanecem não informados para revisão humana.
- Catálogo vazio, item inativo, item de outra unidade ou empresa e item duplicado no mesmo pedido não geram pedido nem aviso de novo pedido.
- A resposta da IA ao cliente e a análise de lead continuam funcionando. Pedidos históricos não são apagados nem alterados.

## Cenários e critérios de aceitação

1. Dado catálogo vazio ou produto alheio ao catálogo, quando a IA sugerir um pedido, então não há `Order` nem aviso.
2. Dado pedido explícito de item ativo da mesma empresa e unidade, quando a IA sugerir o nome cadastrado, então surge um único pedido pendente com ID e nome canônicos do catálogo.
3. Dado item de outra empresa, outra unidade, inativo, nome ambíguo, item repetido ou lista mista válida/inválida, então nenhum pedido é criado.
4. Dado pedido sem mensagem de origem explícita, reanálise ou pedido pendente, permanecem os bloqueios de deduplicação existentes.
5. Nenhum preço não confirmado pela empresa é gravado a partir da análise da IA.

## Segurança, verificação e recuperação

Validação ocorre no backend, dentro da transação de criação, sem confiar na saída da IA. Testes focados cobrem isolamento por empresa/unidade, catálogo vazio, item ativo, correspondência normalizada, lista mista, repetição e avisos. Não há migração; o contrato JSON de `items` só recebe `catalog_item_id` e preserva `name`/`quantity`. Registros históricos ficam intactos. A recuperação de código usa o digest anterior da stack; nenhuma restauração de dados é automática.
