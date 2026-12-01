# Plano

1. Ajustar autorização da compra de número para corresponder ao acesso efetivo de proprietário/superusuário; remover condição visual baseada no total da lista paginada.
2. Reforçar critério determinístico e idempotência da criação de pedidos, mantendo a aprovação humana.
3. Adicionar preferência de alerta de pedido e formulário de alertas na configuração da empresa.
4. Executar testes focalizados e regressão, revisar isolamento, migração e diff.
5. Confirmar saúde do banco, backup recuperável, imagens ARM64 por digest; publicar ambas as stacks e validar rotas e containers.

Recuperação: manter os Compose e digests anteriores e backup do schema antes da migração aditiva. Reverter serviços aos digests anteriores se houver falha; o campo novo tem padrão falso e não bloqueia o código anterior.
