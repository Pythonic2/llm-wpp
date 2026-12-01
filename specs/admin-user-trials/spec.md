# Testes pelo Admin de usuários

## Objetivo e fatos

O acesso de teste pertence à empresa (`Company.trial_expires_at`). Hoje o Admin de Empresas oferece 7 e 14 dias, mas o Admin de usuários não oferece uma ação direta. A liberação não deve alterar checkout ou assinatura Mercado Pago.

## Regras

- Superusuário pode selecionar um usuário proprietário de exatamente uma empresa não arquivada e conceder 7, 14 ou 30 dias de teste nessa empresa.
- Usuários sem empresa própria ou proprietários de várias empresas são ignorados com aviso; nesse caso, a escolha da empresa ocorre no Admin de Empresas.
- Ações de 7, 14 e 30 dias permanecem disponíveis no Admin de Empresas e registram auditoria.
- O prazo conta a partir do momento da concessão e o acesso expira automaticamente no fim dele. Contas inativas continuam inativas; assinaturas e checkouts não são modificados.
- Usuários que não sejam superusuários não podem executar as ações, inclusive por POST forjado.

## Aceitação

- Teste de concessão pelo Admin de usuários para proprietário único, com acesso imediato e expiração.
- Testes de seleção ambígua, usuário sem empresa própria e autorização negada.
- Teste de ausência de alteração em cobrança e auditoria criada.
