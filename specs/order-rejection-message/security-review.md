# Revisão de segurança

- A autorização para rejeitar pedidos continua restrita a administradores da empresa; a mudança não altera consulta, aprovação ou isolamento por tenant.
- O texto de rejeição não contém UUID, dados pessoais, preço nem detalhes internos. A confirmação de pedidos aprovados permanece igual.
- A chave `order-decision:<id>` continua a mesma. Aviso já enviado retorna sem novo envio; resultado incerto ou em envio continua bloqueado. Em falha definitiva, reenvio permitido atualiza o texto da mensagem persistida antes de chamar a Meta, mantendo um único registro.
- A janela de atendimento é verificada antes do envio; fora dela não há tentativa de mensagem livre.
- O teste usa mock da integração. Não envia WhatsApp real nem altera pedidos históricos. Avisos antigos já entregues não são reenviados ou apagados.
