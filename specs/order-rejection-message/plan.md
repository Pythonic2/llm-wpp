# Plano

1. Substituir apenas o texto de rejeição por linguagem direta ao cliente.
2. Atualizar o texto persistido da tentativa existente antes de um reenvio permitido, preservando a chave de idempotência.
3. Executar testes focados, regressão de pedidos, checagens Django/migrations, revisão de segurança e diff.
4. Para a publicação solicitada nesta sessão, confirmar saúde do Neon, backup recuperável, migrations, imagem ARM64 por digest e caminho de recuperação; verificar serviços após a troca.

Falha de build, banco, backup, migração ou verificação pós-deploy interrompe a publicação e exige diagnóstico antes de nova tentativa.
