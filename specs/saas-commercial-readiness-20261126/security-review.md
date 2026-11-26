# Revisão de segurança — 26/11/2026

## Superfícies revisadas

- APIs de empresa, unidade, conversa, pedidos, uso de IA e assinatura exigem autenticação e filtram o recurso pela empresa autorizada. O cancelamento exige o usuário que comprou a assinatura e papel de proprietário; teste de outro usuário confirma 403 e nenhuma chamada ao Asaas.
- Envio manual e templates exigem `Idempotency-Key`; replay preserva a tentativa e rejeita dados divergentes. Em timeout ou resultado incerto, a interface mostra a tentativa para inspeção; não cria outra automaticamente.
- Texto livre e avisos de pedido verificam o último evento de entrada e usam margem de cinco minutos na janela Meta. Respostas automáticas também verificam a janela antes de reservar o envio. Fora dela, só templates de utilidade aprovados, sem variáveis, são oferecidos com consentimento registrado.
- A decisão comercial é gravada antes do envio. Falha de entrega posterior da Meta atualiza o aviso do pedido. Mídia comum não é classificada como comprovante nem encaminhada como tal; mesmo um provável comprovante exige conferência humana.
- Prévia da IA é restrita a administrador da empresa, não envia WhatsApp e só apresenta fontes da unidade autorizada. Eventos de uso guardam contagens, modelo, finalidade e custo estimado, sem prompt, resposta ou dados de contato.
- Webhooks existentes continuam exigindo assinatura Meta ou token Asaas. O processamento preserva metadados anteriores de mensagem.

## Limites e recuperação

- Cancelamento Asaas não foi exercitado contra conta real. A data de término é calculada pelo vencimento da última cobrança mensal paga; histórico incompleto, assinatura divergente ou período encerrado impedem cancelamento automático. Timeout do provedor fica em conciliação para impedir novo DELETE cego.
- Os estados `sending` e `unknown` exigem inspeção humana antes de uma nova tentativa; um worker morto ou resposta Meta perdida não garante entrega. Consultar a conversa/Meta antes de intervenção.
- O limiar de distância RAG de 0,45 é conservador, mas requer calibração com perguntas reais do piloto. Sem contexto suficiente, a IA deve se abster; a prévia explicita fontes e trechos.
- Não houve teste real de entrega WhatsApp, conexão Meta, cobrança Asaas ou recuperação de backup. Esses smoke tests exigem destino operacional e dados de teste autorizados.
- Não gravar ou imprimir valores de `.env`, credenciais, payloads privados ou dados de clientes em logs de deploy.
