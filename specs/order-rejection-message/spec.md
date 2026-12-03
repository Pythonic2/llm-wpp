# Aviso de pedido rejeitado ao cliente

## Problema

O aviso automático de rejeição usa linguagem interna de aprovação e inclui o UUID do pedido. Isso soa impessoal e expõe um identificador sem utilidade para o cliente.

## Regra e critérios

1. Ao rejeitar um pedido e poder enviar mensagem livre na janela do WhatsApp, o cliente recebe um texto curto e respeitoso, sem UUID nem termos do fluxo interno de aprovação.
2. A confirmação de pedido aprovado mantém seu texto e sua lógica atuais.
3. Rejeições já notificadas não disparam outra mensagem. Reenvio manual de uma tentativa com falha usa o texto novo, atualiza o registro da mensagem existente e preserva sua chave de idempotência. Resultado incerto continua bloqueado para reenvio cego.
4. Regras de janela de atendimento, autorização, auditoria da decisão e classificação de falha permanecem vigentes. Nenhuma mensagem real será enviada nos testes.

## Risco e recuperação

Alto risco por afetar mensagem automática ao cliente. Testes cobrem texto enviado, ausência de UUID, aprovação, reenvio após falha e ausência de duplicação. Sem migration ou alteração de dados históricos. Recuperação de código pelo digest anterior; mensagem já entregue não pode ser retirada.
