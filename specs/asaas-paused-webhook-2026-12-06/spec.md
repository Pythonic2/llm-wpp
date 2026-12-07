# Recuperação da fila de webhook Asaas

## Evidência e objetivo

A configuração de produção está habilitada, mas interrompida. O endpoint público responde e a conta local não registrou eventos Asaas. Um exemplo real de `PAYMENT_CREATED` fornecido pelo titular contém `&` no identificador do evento. A validação atual `^[A-Za-z0-9_-]+$` devolve 400 antes de localizar a assinatura, o que explica as falhas repetidas. O Asaas considera sucesso somente HTTP 200 e interrompe a fila após 15 falhas consecutivas; eventos com mais de 14 dias podem ser perdidos.

## Cenários e critérios

1. Um evento autenticado com ID no formato `evt_<parte>&<sufixo>` é aceito quando a assinatura local pertence ao ambiente correto: HTTP 200, um `BillingEvent` único e reconciliação enfileirada.
2. A reentrega do mesmo evento responde 200 sem duplicar o registro; as regras financeiras seguem a reconciliação com consulta ao Asaas, nunca o payload isolado.
3. IDs vazios, longos ou com caracteres de controle e token incorreto continuam rejeitados. Outros eventos e contratos de autenticação permanecem inalterados.
4. Antes de reativar a fila: testes, backup recuperável, migrations, saúde do banco, imagem ARM64, endpoint público e worker. Depois: validar HTTP 200 nos logs do Asaas, novos `BillingEvent` e estado da fila.

## Limites e recuperação

Não criar cobrança, alterar assinatura, rotacionar token ou editar eventos do Asaas. A reativação da fila reenviará eventos pendentes e pode atualizar estados de cobrança; ela ocorrerá somente depois da correção publicada e validação da infraestrutura. Em falha, manter a fila interrompida e voltar ao digest anterior, preservando os eventos financeiros para conciliação. A fonte de verdade do pagamento continua o Asaas.
