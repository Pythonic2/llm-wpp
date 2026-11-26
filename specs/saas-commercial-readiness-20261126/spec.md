# Prontidão comercial do SaaS

## Estado observado

O SaaS combina WhatsApp Cloud API, atendimento humano e IA, RAG, pedidos, vendas e cobrança. A revisão estática de 26/11/2026 identificou: mídia recebida tratada indiscriminadamente como comprovante; conversas fechadas que não reabrem; decisão de pedido sem estado de entrega ao cliente; texto livre sem guarda de janela; nome de contato sobrescrito; repetição manual com chave nova; baixa visibilidade de saúde, qualidade da IA e custo por empresa. O cadastro público exige checkout antes do primeiro uso.

## Objetivo

Permitir que um cliente configure, teste e opere o atendimento com segurança, identifique falhas recuperáveis e compreenda o resultado e o custo do serviço. Implantar a versão validada no Raspberry Pi e preparar a implantação Cloud Run após a escolha do destino.

## Decisões e limites

- Preservar contratos atuais e dados existentes; preferir migrations aditivas.
- Resposta a imagem/documento comum deve ser neutra. Comprovante requer classificação explícita e revisão humana; a IA nunca confirma pagamento.
- Mensagens de texto livre só podem ser enviadas quando a janela de atendimento da Meta estiver aberta. Fora dela, mostrar bloqueio e, quando configurado, oferecer template aprovado.
- Decisão comercial e notificação ao cliente são estados separados; falhas devem ser visíveis e recuperáveis sem duplicar envios.
- Consentimento e descadastro existentes continuam obrigatórios para follow-up automático.
- Piloto comercial focado em vendas consultivas pelo WhatsApp.
- Cancelamento solicitado pelo cliente interrompe a recorrência no Asaas e mantém acesso local até o próximo vencimento mensal da cobrança paga, conforme consulta pontual ao provedor. Uma divergência ou histórico incompleto exige revisão humana. A [documentação do Asaas](https://docs.asaas.com/reference/remove-subscription) confirma que a remoção da assinatura interrompe cobranças futuras e preserva as já pagas.
- O projeto `gestcloud-500200` configurado no `gcloud` não contém serviço deste SaaS; o usuário informou que ainda não existe projeto Cloud Run do Gest Tech. A criação de infraestrutura aguarda escolha explícita do projeto/destino.
- Nunca usar dados reais para testes nem alterar credenciais. O pedido desta conversa autoriza o deploy em destino identificado após validação e revisão.

## Cenários e critérios de aceitação

| ID | Dado / Quando / Então | Verificação |
| --- | --- | --- |
| C1 | Dada foto ou documento sem evidência de pagamento, quando chega pelo webhook, então a resposta não afirma nada sobre pagamento nem o encaminha como comprovante. | Teste task/webhook com mídia comum. |
| C2 | Dada conversa fechada, quando chega mensagem nova, então ela reabre e aparece na fila; pausas humanas são preservadas de forma explícita. | Teste webhook e listagem. |
| C3 | Dado nome editado, quando webhook omite perfil, então o nome não é apagado. | Teste webhook. |
| C4 | Dado envio manual repetido após resposta incerta, então a mesma chave identifica a mesma tentativa e o cliente consegue consultar seu estado. | Teste API e interface. |
| C5 | Dada janela Meta fechada, então texto livre não sai; o operador recebe causa e próxima ação. | Teste API com relógio controlado. |
| C6 | Dado pedido aprovado e falha de envio, então a aprovação persiste, a falha fica visível, e novo envio não duplica após resposta incerta. | Teste de falha, retry e idempotência. |
| C7 | Dada empresa nova, então existe roteiro de ativação e teste de perguntas antes de habilitar IA. | Teste API/UI e revisão manual. |
| C8 | Dada resposta IA, então a origem do contexto e confiança podem ser inspecionadas e contexto fraco provoca encaminhamento seguro. | Teste serviço e interface. |
| C9 | Dada fila de operação, então falhas, espera humana, leads e pedidos acionáveis são visíveis. | Teste dashboard/UI. |
| C10 | Dado pedido aprovado, então registrar venda a partir dele pré-preenche o formulário e preserva revisão humana. | Teste UI e contrato de venda. |
| C11 | Dada empresa, então consumo e custos estimados de IA são agregados sem cruzamento de tenants. | Teste API/modelo. |
| C12 | Dado número conectado, então o cliente vê saúde por número, não apenas configuração global. | Teste API/UI. |
| C13 | Dado cliente pagante, então a gestão da assinatura deixa claro o estado e o caminho de cancelamento decidido pelo proprietário. | Teste API/UI. |
| C14 | Dado release validado, então Raspberry Pi e Cloud Run têm versão, saúde e recuperação documentadas. | Verificação de deploy sem dados reais. |

## Requisitos não funcionais e abuso

- Isolamento por empresa/unidade em toda consulta nova; permissões no servidor.
- Assinatura de webhook e chave idempotente continuam obrigatórias. Falha ambígua nunca provoca reenvio automático cego.
- Não expor tokens, prompts sensíveis, dados pessoais ou texto de mensagens em métricas/logs.
- Observabilidade deve permitir correlação por IDs internos, status e horários, sem armazenar segredo.
- Migrações aditivas; rollback da aplicação preserva dados novos.
