# Empresa pendente não aparece no CRM

## Objetivo
Uma empresa adicional só pode aparecer na seleção do CRM e receber operações após pagamento aprovado no ambiente Mercado Pago vigente, ou concessão explícita de teste pelo admin. Criar o checkout mantém a empresa pendente no banco para conciliação, sem liberar acesso.

## Cenários e critérios
- Proprietário comum e superusuário que iniciam checkout e retornam sem pagar não veem a empresa em login, sessão ou lista; acesso direto à empresa e criação de número retornam 404.
- O status do checkout continua consultável para retomar o pagamento.
- Após conciliação de pagamento, a empresa aparece e pode ser usada. Empresas legadas e testes concedidos explicitamente seguem acessíveis.
- O Django Admin mantém sua gestão administrativa separada do CRM.
- A checagem de cobrança do número consulta o estado atual da empresa após revogação administrativa, mesmo se o número tiver relação Django em cache.
- A tela de WhatsApp oferece uma ação visível para pedir outro número, que abre a contratação de empresa adicional e mostra o valor antes da compra.

## Plano e matriz de verificação
1. Aplicar `accessible_companies()` também aos resultados para superusuários e remover a exceção de disponibilidade na guarda de rotas do CRM.
2. Testar checkout pendente, lista, login, acesso direto e número para superusuário; testar liberação após pagamento, empresa legada e revogação de teste com relação em cache.
3. Executar testes de cobrança/acesso, teste React da ação de outro número, build, `manage.py check` e conferir ausência de migrations.
4. Antes de publicar: verificar Neon, backup recuperável, imagens ARM64 por digest e plano de reversão. Após publicar: conferir sessão, containers e webhook.

## Falhas e recuperação
Sem migração ou exclusão de dados. Uma pendência permanece no banco, mas não fica utilizável. Se a nova guarda bloquear empresa paga, restaurar os digests anteriores dos Compose e investigar a conciliação; não marcar pagamento como aprovado manualmente.
