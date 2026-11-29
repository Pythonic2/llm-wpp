# Unidades e números pagos

> Histórico da decisão anterior. A regra vigente está em `specs/company-only-workspaces/spec.md`.

## Evidência e decisão
O plano atual oferece uma unidade e um número. A tela permite criar unidade por um limite antigo e aponta para compra de outra empresa. O usuário definiu R$ 89,90 mensais por unidade adicional na empresa atual, incluindo uma vaga de WhatsApp, e R$ 29,90 mensais por número além da vaga da unidade.

## Regras
- Só o proprietário inicia a assinatura de unidade ou número. Admin pode configurar unidades e mover números dentro da capacidade contratada.
- A unidade adicional só é criada após confirmação de pagamento consultada diretamente no Mercado Pago. Reenvio de webhook não duplica unidade.
- A unidade padrão tem uma vaga. Cada unidade adicional paga tem uma vaga. Vagas extras pertencem à unidade escolhida e não podem ser usadas por outra.
- Assinaturas vencidas ou revogadas deixam de dar capacidade; dados históricos são preservados. Tenants legados mantêm acesso existente até migração.
- O checkout de teste continua bloqueado no domínio público enquanto as credenciais são de sandbox.

## Cenários e verificação
1. Sem pagamento, POST de criação direta de unidade recebe erro; compra pendente não aumenta limite. Teste API.
2. Pagamento aprovado cria uma unidade uma vez, com uma vaga. Teste de conciliação duplicada.
3. Compra de número exige unidade da mesma empresa; mover/conectar número sem vaga na unidade recebe erro. Testes de tenant e quota.
4. Revogação reduz capacidade sem apagar unidade ou histórico. Teste de conciliação.
5. Interface mostra preços corretos, fluxo de unidade e tour com passos de cobrança e vínculo. Testes React.

## Falhas e recuperação
Em falha da API do provedor, checkout permanece pendente/em revisão e não libera capacidade. Migração de esquema é aditiva. Restaurar imagem anterior e backup do banco se necessário; não apagar registros de pagamento para fazer rollback.
