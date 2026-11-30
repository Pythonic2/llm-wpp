# Cobrança Mercado Pago, unidades e exclusão de empresas

## Objetivo e decisões

- O Mercado Pago é o único provedor operacional. Não há rota, tarefa, configuração, cliente ou campo ativo do provedor anterior.
- O plano básico custa R$ 149,90/mês por empresa inicial, com uma unidade de negócio e um número WhatsApp. Cada empresa adicional custa R$ 89,90/mês, com sua própria unidade e seu próprio número. Cada número adicional custa R$ 29,90/mês e pertence à empresa contratante.
- A migração remove tentativas antigas de checkout e IDs de cliente, somente se não houver cobrança paga nem assinatura vinculada. Empresas no plano básico anterior passam ao v3; dados existentes não são apagados nessa conversão.
- O Django Admin permite que staff com permissão `delete_company` e papel ADMIN/OWNER na empresa exclua essa empresa com seus dados dependentes. Uma assinatura externa ainda pendente, em revisão ou paga bloqueia a exclusão até cancelamento ou conciliação. Exclusão em lote continua desabilitada.
- Credenciais ficam em ambiente privado. Nenhum cartão é armazenado no CRM. O acesso só é liberado após pagamento aprovado consultado na API e confirmação do e-mail.

## Ajuste de 30/11/2026: número adicional na mesma empresa

- O proprietário pode contratar quantos números adicionais precisar na empresa atual por R$ 29,90/mês cada. O botão da tela WhatsApp abre uma oferta própria; ele não cria outra empresa nem outro segmento.
- Cada compra gera uma assinatura mensal independente, vinculada à empresa e à unidade padrão. Checkout pendente, retorno do navegador e webhook sem pagamento aprovado não aumentam a capacidade. A vaga é liberada após conciliação de pagamento aprovado no Mercado Pago; cancelamento ou inadimplência encerram a vaga conforme a regra de acesso pago vigente.
- Cadastro manual, integração Meta, reativação e envio por um número continuam verificando a capacidade no servidor. Uma vaga paga permite exatamente mais um número ativo. Proprietário de outra empresa não pode comprar vaga nesta empresa; repetição da mesma chave não cria assinatura duplicada.
- Empresas legadas preservam a capacidade dos números já cadastrados em cada unidade, inclusive inativos, fixada por migração aditiva. Depois disso, novas vagas exigem pagamento. Unidades históricas permanecem consultáveis, mas a contratação de outro segmento continua sendo uma nova empresa.
- O frontend consulta os preços pela API e mostra R$ 29,90 antes do checkout. O login e perfil de cobrança devem responder sem erro 500 antes da publicação.

| ID | Cenário | Verificação |
| --- | --- | --- |
| N1 | Proprietário compra número extra na empresa atual, R$ 29,90/mês. | API e interface. |
| N2 | Checkout pendente não libera número; pagamento aprovado libera uma vaga. | Teste de assinatura e capacidade. |
| N3 | Repetição e acesso cruzado não criam compra indevida. | Teste de idempotência e autorização. |
| N4 | Legado preserva números cadastrados; novos números precisam de vaga paga. | Migração e teste de regressão. |
| N5 | Login, perfil, webhook e preço público funcionam após deploy. | HTTP e saúde da stack. |

## Critérios de aceitação e matriz de testes

| ID | Cenário | Verificação |
| --- | --- | --- |
| C1 | Preços e limites retornam 149,90/89,90/29,90 e 1/1. | API pública, modelos e testes. |
| C2 | Empresa adicional e número extra usam checkout mensal e escopo de proprietário. | Testes API com cliente simulado. |
| C3 | Número só pertence a unidade e empresa correspondentes. | Testes de unidade e número. |
| C4 | Checkout repetido não cria assinatura duplicada; resposta incerta não é repetida automaticamente. | Testes de idempotência/falha. |
| C5 | Webhook exige assinatura válida, consulta assinatura e pagamento, deduplica e rejeita divergências. | Testes de webhook e conciliação. |
| C6 | Pagamento de teste não libera acesso no domínio público. | Teste de permissões. |
| C7 | Interface mostra oferta e controles de unidades legíveis. | Testes e build frontend. |
| C8 | Migração rejeita assinaturas pagas antigas e apaga somente tentativas antigas. | Teste de migração e conferência prévia do banco. |
| C9 | Admin autorizado apaga empresa, vendas, números, conversas e checkouts dependentes; outra empresa permanece. | Teste de cascata e escopo. |
| C10 | Admin não apaga empresa com assinatura ativa ou sem permissão. | Teste de segurança. |

## Publicação e recuperação

Antes do deploy, conferir Neon, backup recuperável, migrations pendentes, testes e digests. A migração de limpeza é destrutiva e requer dump anterior validado. O webhook `/pag` deve alcançar o backend por HTTPS. Credenciais de teste não devem habilitar compra pública; a produção exige credenciais de produção fornecidas por canal privado e checkout real validado. Voltar à imagem anterior não desfaz a migração: para restaurar dados apagados seria necessária restauração explícita do backup, sujeita a autorização separada.
