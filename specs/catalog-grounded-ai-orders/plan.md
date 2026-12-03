# Plano

1. Validar todos os itens propostos pela análise contra o catálogo ativo da empresa e unidade da conversa, exigindo menção do nome na mensagem de origem.
2. Gravar o nome e ID canônicos dos itens; não gravar preços ou total inferidos pela IA. Manter a restrição única por mensagem de origem e a aprovação humana.
3. Executar testes focados e regressão de pedidos, `manage.py check`, verificação de migrações e revisão de segurança/diff.
4. Antes da publicação solicitada: confirmar Neon, migrations, backup recuperável, versões/digests atuais e caminho de recuperação. Publicar somente após todas as condições essenciais passarem; validar contêineres e fluxo sem enviar mensagem real.

## Matriz de falhas

| Falha | Efeito esperado | Verificação |
| --- | --- | --- |
| Catálogo vazio ou item não encontrado | Sem pedido e sem aviso | Teste de análise |
| Item inativo ou de outro tenant/unidade | Sem pedido e sem aviso | Testes de isolamento |
| IA retorna preço ou item inventado | Preço ignorado; item inválido bloqueado | Teste de payload |
| Reanálise ou concorrência | Um pedido por mensagem de origem | Constraint e regressão |
| Banco, backup, imagem ou host indisponível | Publicação interrompida | Checagens pré-deploy |
