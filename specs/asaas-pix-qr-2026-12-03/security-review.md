# Revisão de segurança e publicação

- O token de status é UUID opaco já usado no checkout; o novo endpoint aceita apenas GET, aplica limite de 60 chamadas/minuto por IP e devolve só a instrução Pix. A resposta é `no-store`, com cache interno de 30 segundos para reduzir chamadas ao Asaas.
- Antes de mostrar QR, valida provedor, ambiente, status pendente, assinatura ativa, cliente, ciclo mensal, referência externa, tipo PIX e valor de todas as cobranças listadas. Pagamentos divergentes causam erro sem expor detalhes.
- O retorno de QR não altera o status nem concede acesso. Apenas o webhook autenticado seguido de consulta independente ao Asaas marca o checkout pago.
- `notificationDisabled` impede notificações de cobrança no Asaas para clientes Pix novos. Clientes Pix pendentes existentes foram verificados pelo identificador e referência externa antes da alteração pontual.
- A URL de fatura agora aceita `_` no identificador fornecido pelo Asaas, mantendo HTTPS e host exato do provedor.
- Falhas e atrasos do provedor exibem espera/retry na tela; nenhum novo POST de cobrança é disparado pelo endpoint de QR.
- Risco residual: o navegador precisa permitir imagens `data:` para renderizar a imagem Base64 enviada pelo Asaas; o Copia e Cola permanece disponível. A confirmação do cadastro da primeira empresa ainda depende do e-mail Gest Tech.

## Recuperação

Backup privado pré-publicação e Compose/imagens anteriores devem permanecer disponíveis no Raspberry Pi. Como não há alteração de esquema, voltar aos digests anteriores restaura o comportamento anterior sem rollback de banco. Desativar notificações de clientes Pix existentes é reversível no cadastro Asaas, caso solicitado.
