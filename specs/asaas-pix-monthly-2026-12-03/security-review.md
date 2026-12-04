# Revisão de segurança e cobrança

- Entrada: CPF/CNPJ é exigido e validado pelo servidor somente para Pix. O documento não é persistido localmente; a API o envia ao Asaas por HTTPS. O hash de idempotência não contém o documento em texto claro.
- Autorização: a consulta pública usa token aleatório de checkout; a lista de mensalidades continua restrita aos proprietários. O webhook exige o token Asaas antes de consultar qualquer pagamento.
- Conciliação: criar cliente, assinatura ou receber callback/webhook não concede acesso. A API consulta assinatura e cobrança, conferindo ID, cliente, referência local, método Pix, ciclo mensal, valor e estado pago. Divergência falha fechada.
- Repetição: tentativas de POST com resultado inconclusivo ficam em revisão; respostas definitivas podem reutilizar o cliente Asaas já salvo. A cobrança inicial sem link é reconsultada por tarefa agendada, webhook e rotina periódica.
- Navegação: link `invoiceUrl` é aceito apenas de host HTTPS oficial do ambiente Asaas. URL de retorno conduz à página de estado, que consulta o banco; o retorno do navegador não ativa a assinatura.
- O valor da chave Pix não foi incluído em código, Compose, logs ou documentos. A conta de produção respondeu à consulta somente leitura com uma chave ativa; nenhum pagamento real foi criado no teste.
- Risco residual: pagamentos criados antes da gravação do ID local dependem de nova conciliação; a rotina periódica e a tarefa de 30 segundos cobrem a recuperação. Mais de 100 cobranças na mesma assinatura exigem paginação futura, como no fluxo de cartão atual. Durante rollback, a imagem anterior não concilia Pix; suspender novas compras Pix e acompanhar assinaturas já criadas no Asaas até restaurar a versão atual.
