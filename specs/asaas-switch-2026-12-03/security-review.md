# Revisão de segurança

## Superfícies e controles

- O checkout Asaas usa URL fixa HTTPS e chave privada do ambiente. O ID local vai em `externalReference`; dados de cartão não entram no CRM. A requisição de criação é marcada antes do POST para que timeout ambíguo não gere uma segunda assinatura.
- O webhook exige `asaas-access-token` com comparação em tempo constante, limita o corpo, grava o ID do evento e enfileira a conciliação. O evento `CHECKOUT_PAID` exige ID e referência local correspondentes; o worker consulta cobranças e assinatura diretamente no Asaas antes de conceder acesso. Callback do navegador não altera pagamento. A conciliação diária cobre falha ou perda de tarefa.
- Compra extra continua exigindo proprietário na empresa indicada; a vaga só aumenta com checkout pago. O filtro de acesso em produção aceita registros pagos dos dois provedores durante a transição; sandbox não usa os pagos de produção.
- O Admin permite exclusão em lote para superusuário, mas impede apagar empresas e checkouts vinculados a cobrança externa ainda pendente, em revisão ou paga. Staff conserva as permissões anteriores. Relações `RESTRICT`/`PROTECT` seguem ativas.
- A migração 0034 só adiciona campos e escolha de provedor. A reversão de imagem não apaga registros; reversão de schema não deve ocorrer enquanto houver checkout Asaas.

## Achados e limites

1. **Alto, bloqueio operacional:** as variáveis Asaas no Portainer estão vazias ou em sandbox. A tentativa de consultar a API usando o token colado na conversa foi rejeitada pela revisão automática por expor credencial no comando. O `.env` local recebeu apenas os nomes e valores não secretos; o usuário precisa preencher os segredos e enviar as variáveis ao Portainer antes da publicação.
2. **Médio, validação externa:** a integração Asaas passou com cliente simulado, mas ainda não foi possível fazer verificação ponta a ponta na conta de produção nem verificar os eventos configurados no webhook. Não publicar checkout real sem esses gates.
3. **Médio, cobranças antigas:** quatro assinaturas Mercado Pago retornaram `pending`; uma está marcada `paid` localmente sem ID nem data de pagamento. A pesquisa de pagamentos por referência retornou zero para as quatro. A tentativa de cancelar a primeira assinatura via `PUT /preapproval/{id}` recebeu HTTP 400, sem alteração de estado. Nenhum registro local foi apagado. Manter os vínculos até que o provedor aceite o cancelamento ou o operador o confirme no painel.
4. **Baixo, auditoria:** superusuário pode apagar registros financeiros já encerrados, conforme solicitado. O backup anterior à limpeza é o caminho de recuperação; o Admin não recria registros excluídos.
