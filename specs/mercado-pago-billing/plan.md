# Plano

1. Criar o plano v3 e implementar assinatura Mercado Pago com webhook autenticado e conciliação.
2. Retirar o provedor anterior de código, configuração, endpoints, tarefas, interface e banco. A migration falha se achar cobrança paga ou assinatura vinculada.
3. Migrar empresas do plano básico anterior para v3; preservar os dados existentes e aplicar os novos limites de acesso.
4. Permitir exclusão em cascata de empresas no Admin para staff com permissão e papel na empresa, bloqueando assinatura externa ativa.
5. Corrigir a tela de unidades, testar backend/frontend e revisar segurança.
6. Fazer préflight de Neon, backup, imagens e deploy nas stacks `saas` e `front-saas` se houver credenciais de produção e todas as condições essenciais passarem.

O push para `main` gera imagens ARM64. A automação de deploy no Raspberry requer fixar digest, executar migrations e conferir saúde antes de atualizar as stacks; um push isolado não publica a mudança.

## Plano do número adicional

1. Criar migração aditiva que fixa as vagas legadas por unidade, preservando números ativos e inativos.
2. Abrir checkout mensal de R$ 29,90 para o proprietário da empresa, com chave idempotente e vaga vinculada à unidade padrão.
3. Liberar exatamente uma vaga após pagamento aprovado; aplicar o limite em cadastro manual, Meta e reativação.
4. Mostrar oferta própria no WhatsApp, preço da API e retorno ao checkout. Testar autorização, concorrência, cancelamento, frontend e login.
5. Validar Neon, backup e imagens ARM64 antes de fixar digests e atualizar Portainer; verificar preço, login, webhook, migrations e containers. Em falha, restaurar os Compose anteriores. A migração aditiva não apaga dados.
