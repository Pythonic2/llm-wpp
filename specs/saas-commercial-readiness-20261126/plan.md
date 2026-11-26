# Plano e desenho

1. Corrigir o fluxo de entrada e resposta: webhook preserva contato e reabre conversa; task de mídia responde de forma neutra; classificação de comprovante exige evidência e revisão.
2. Criar guarda central da janela Meta e estados de envio. API manual e decisões de pedido usam a mesma regra, com códigos de erro operáveis e persistência da falha.
3. Tornar tentativas manuais rastreáveis na interface; preservar chave até resultado definitivo e consultar estado antes de repetir.
4. Tornar onboarding, qualidade da IA, fila operacional e saúde por número visíveis com mudanças pequenas sobre as APIs atuais.
5. Instrumentar consumo de IA por empresa e revisão dos resultados; evitar log com conteúdo privado.
6. Conectar pedido aprovado ao formulário de venda; manter confirmação humana.
7. Incorporar gestão de assinatura após decisão de cancelamento. Testar sandbox antes de qualquer efeito em produção.
8. Executar testes focais, regressão, revisão de segurança, build, diff e checklist de implantação. Implantar destinos autorizados somente após GO.

## Arquitetura e alternativas

Para envios, uma tabela/estado persistido é preferível a inferir sucesso pela resposta HTTP, pois a Meta pode aceitar a mensagem antes de um timeout. Reusar o registro `Message` e adicionar estado mínimo evita uma fila paralela de complexidade maior. Para respostas IA, limiar conservador de relevância e revisão humana são preferíveis a trocar modelo/RAG inteiro. Para saúde, aproveitar timestamps e status existentes; probes sintéticos externos ficam para outra fase.

## Recuperação

- Guardar imagens/versões anteriores e não reverter migrations aditivas durante rollback de aplicação.
- Pausar IA e follow-up por empresa/número se houver regressão em mensagens.
- Em envio incerto, consultar estado na Meta antes de reprocessar; nunca reemitir automaticamente com chave nova.
- Cloud Run requer definir projeto e arquitetura de API, worker, agendador, Redis, armazenamento e segredos. Não criar recursos antes dessa decisão; o destino previamente presumido não contém o SaaS.
