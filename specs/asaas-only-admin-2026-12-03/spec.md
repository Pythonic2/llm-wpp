# Asaas como único provedor e Admin completo para superusuário

## Evidências e decisões

- Em 03/12/2026, após a limpeza manual feita durante a sessão, o Neon contém um checkout Mercado Pago em `pending`, sem ID nem data de pagamento; a assinatura externa está `pending` e a busca de pagamentos por referência retornou zero. A conta Asaas está `APPROVED`, sem assinaturas nem pagamentos.
- O usuário afirma que não há cobranças ou assinaturas reais e autoriza a troca integral. O único checkout legado pode ser removido após backup novo e verificação final. Migrations históricas permanecem para permitir instalações novas e upgrades; não há rota, tarefa, configuração ou código operacional do Mercado Pago na versão final.
- O Admin deve cobrir **todos os modelos de negócio**. Para superusuário, qualquer registro pode ser visto e editado; a exclusão de registros com cobrança externa aberta fica disponível após o cancelamento, conforme autorização do usuário. A tela de confirmação mostra os registros dependentes; relações `PROTECT` e `RESTRICT` exigem excluir dependentes antes do registro principal. Tabelas internas do Django ficam fora do escopo, conforme escolha do usuário.

## Cenários e critérios de aceitação

1. Cadastro e compras extras criam checkout Asaas; resposta de pagamento retorna URL segura e mantém estado pendente até conciliação verificada.
2. Webhook `/api/webhooks/asaas/` exige token, persiste evento, deduplica efeito e só libera acesso após consulta ao Asaas. Eventos de renovação, atraso, estorno e cancelamento refletem acesso corretamente.
3. Não há import, rota, tarefa, credencial exigida, variável de Compose ou escolha operacional Mercado Pago. A API pública anuncia apenas Asaas. O frontend não instrui cliente a usar Mercado Pago.
4. Migration `0035` falha se encontrar checkout Mercado Pago com pagamento, data paga, status inesperado ou assinatura Asaas; remove apenas tentativas legadas confirmadas como não pagas. Migration `0036`, em transação separada, remove a coluna específica do Mercado Pago e define Asaas como padrão.
5. Todos os modelos do app `saas` aparecem no Admin e superusuário tem permissões de ver, alterar e solicitar exclusão dos objetos sem cobrança externa aberta; checkouts, clientes de cobrança, eventos e empresas com checkout ativo exigem cancelar a cobrança antes. Operador não recebe novos poderes. Campos editáveis de negócio ficam disponíveis ao superusuário; campos gerados pelo banco e IDs imutáveis não entram no formulário.
6. A exclusão individual e em lote mostra dependências na confirmação; um `PROTECT`/`RESTRICT` impede a exclusão até que os dependentes sejam removidos. Não há exclusão silenciosa em cascata de um plano para empresas.
7. Segredos ficam em `.env` privado e Portainer; URL de webhook e eventos são conferidos na conta Asaas. Deploy usa imagem por digest após testes, migration, backup e caminho de recuperação.

## Matriz de verificação

| Critério | Testes e verificação |
| --- | --- |
| Checkout e autorização | Testes API de signup, compras extras, idempotência, conflito e erro ambíguo |
| Eventos e acesso | Testes de token, replay, pagamento confirmado, atraso, estorno, cancelamento e isolamento |
| Retirada do Mercado Pago | Busca estática fora das migrations e docs históricas, testes de URLs, Compose e settings |
| Migração | Teste com checkout legado não pago e falha para pago; `makemigrations --check`; plano real no Neon |
| Admin | Teste por modelo, por objeto, edição, exclusão em lote, confirmação e dependência protegida |
| Publicação | Neon `SELECT 1`, backup `pg_restore`, conta/webhook Asaas, digests, HTTP, containers e filas |

## Segurança e recuperação

O webhook recebe apenas POST com token validado e corpo limitado. O callback do navegador não concede acesso. Falha ambígua de criação não reenvia POST automaticamente. Superusuário pode remover registros financeiros ou operacionais, inclusive históricos; a confirmação do Admin deve deixar a consequência visível. Backups são o caminho de recuperação de dados; restauração exige autorização separada. Se houver checkout Asaas depois da virada, rollback de imagem exige conciliação desse checkout antes de reativar a versão anterior.
