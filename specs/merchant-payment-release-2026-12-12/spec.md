# Recebimentos Mercado Pago por empresa

Risco alto: pagamentos, webhook, isolamento por empresa e produção. O usuário solicitou publicação do fluxo completo em 12/12/2026; push e deploy estão autorizados pelo AGENTS.md. Asaas comercial permanece desabilitado.

## Objetivo e fatos

O administrador cadastra o token da própria conta, revisa produtos/serviços do catálogo no pedido, aprova e gera um link público com os itens. Pode copiar ou enviar o link pelo WhatsApp. Só um pagamento confirmado na API do vendedor gera venda e recebimento no Financeiro/Dashboard.

O código existente contém esse fluxo para cartão e Pix, mas o evento `sale` é emitido pelos signals e rejeitado pelo publicador. A API Preferences do Mercado Pago mantém saldo em conta disponível mesmo excluindo outros meios. A decisão sobre aceitar saldo está pendente com o usuário; não alterar essa regra sem resposta. O webhook Pix existe, mas ainda falta confirmação real em sandbox.

## Critérios e matriz

| Cenário | Resultado e evidência exigidos |
| --- | --- |
| Pedido revisado com produto e serviço | Preferência contém os itens e total aprovado; link reutilizado; teste de API |
| Cartão/Pix confirmado com assinatura válida | Consultar vendedor, ambiente, moeda BRL, método, referência, ID e total; uma venda e recebimento; teste completo até Financeiro |
| Evento repetido | Não duplicar venda/recebimento; eventos pós-commit executados no teste |
| Outro pagamento no mesmo pedido | Não ocultar uma segunda cobrança como duplicata; rejeitar e exigir conciliação |
| Evento pendente/recusado | Sem venda nem recebimento |
| Referência externa inválida ou de outra empresa | Sem erro 500 e sem atribuição cruzada |
| Estorno integral | Um reembolso, venda cancelada e financeiro atualizado; teste repetido |
| Atualização em tempo real | Evento `sale` publicado após commit, sem conteúdo financeiro/pessoal; frontend invalida Vendas/Financeiro |
| Publicação | Neon saudável, migrations conferidas, backup restaurável, testes, ARM64 por digest e recuperação registrados |
| Liberação de cobranças reais | Compra com Comprador de teste, webhook assinado real e efeito no CRM verificados; não considerar mocks como prova externa |

## Ajustes pedidos em 13/12

| Cenário | Aceite e verificação |
| --- | --- |
| Pedido aprovado | Apenas copiar checkout ou enviar pelo WhatsApp. Copiar grava no primeiro clique somente o endereço público do pedido na origem correta. Se a permissão falhar, mostrar o endereço selecionável. Testar clipboard, rejeição de webhook, erro, envio e pagamento concluído. |
| Lista de pedidos e integração | Estados em português, valores em reais, filtro acessível, responsivo, credenciais recolhidas ao conectar, ambiente explícito. Conferir em navegador largo e estreito com dados fictícios. |
| Sem ID de pagamento | Buscar pela referência do checkout no servidor e validar o pagamento individual na conta correta antes de dar baixa. Testar sem resultado, escopo errado, divergência e duplicidade. Atualizar o status sem botão de consulta. |
| Conta de teste na plataforma | Mostrar o ambiente no painel e no pedido público. Pagamento de teste do Mercado Pago muda o checkout de teste, sem contaminar Vendas, enviar confirmação real ou inflar o Financeiro. Exercitar o caminho produtivo com respostas simuladas em banco descartável. |
| Logotipo | Administrador envia imagem diretamente em seção própria, visualiza ou remove a associação. Restringir tipo, tamanho e empresa. Sem indexação ou envio pela IA. Testar isolamento, arquivo inválido e leitura pública pelo pedido. |

## Limites e recuperação

Não processar cartão no CRM, não copiar credenciais para Git/documentos/logs e não usar contas de clientes em ensaios. Não disparar mensagens reais sem ação explícita. Não alterar banco/credenciais/planos ou DNS. Preservar dados e migrations no retorno aos digests anteriores. Se faltar gate essencial, publicar somente correções seguras mantendo cobranças reais bloqueadas e explicitar o impedimento.
