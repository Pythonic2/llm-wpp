# Matriz de verificação

| Critério | Verificação |
| --- | --- |
| Cartão preservado | teste de checkout existente |
| Documento válido e método explícito | testes de serializer e compra |
| Pix mensal manual | teste dos payloads cliente/assinatura |
| Cobrança visível | teste da API e build/frontend |
| Acesso só após pagamento | testes de conciliação e webhook |
| Idempotência e falha inconclusiva | testes de repetição e revisão |
| Renovação e cancelamento | testes de vencimento, link e cancelamento |
| Publicação | banco, backup, migrations, digests e saúde das stacks |
