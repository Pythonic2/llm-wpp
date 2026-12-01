# Plano

1. Reutilizar a operação transacional existente no `CompanyAdmin` para preservar regras e logs.
2. Expor ações de 7, 14 e 30 dias no `UserAdmin` e adicionar 30 dias no `CompanyAdmin`.
3. Testar permissões, isolamento, prazo, expiração e cobrança; checar migrations e sistema.
4. Antes do deploy: saúde do banco, backup recuperável, build ARM64 por digest e plano de recuperação. Publicar somente os serviços backend da stack `saas`.
