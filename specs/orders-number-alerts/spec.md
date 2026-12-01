# Número extra, pedidos da IA e alertas

## Objetivo

Permitir a contratação de um número adicional por R$ 29,90 na empresa atual, impedir pedidos duplicados gerados pela IA e dar ao administrador controles claros para receber alertas de conversas quentes e pedidos pendentes no WhatsApp.

## Fatos observados

- A lista de empresas apresenta superusuários como proprietários, mas a API de cobrança exige `Membership` de proprietário e esconde o botão para superusuários sem esse vínculo.
- A análise de vendas cria um pedido por mensagem de origem distinta, mesmo quando outro pedido da conversa aguarda aprovação.
- A API já guarda preferência e telefone para alertas de leads quentes; não existe formulário correspondente no frontend. Avisos de pedidos dependem apenas do telefone, sem opção separada.

## Regras e cenários

1. Dada uma empresa ativa, seu proprietário ou superusuário pode abrir o checkout de um número extra. Outros usuários e empresas sem acesso ativo não podem. A vaga só é liberada após pagamento confirmado.
2. Dada uma conversa com pedido aguardando aprovação, uma nova análise da IA não cria outro pedido. Após decisão humana, um novo pedido exige nova solicitação explícita do cliente, posterior à decisão. A mesma mensagem nunca gera dois pedidos.
3. A IA só prepara pedido quando a mensagem de origem do cliente solicita compra, encomenda ou reserva de modo explícito e a análise informa item/serviço e quantidade ou escopo. Cotação, dúvida ou mensagem vaga não bastam.
4. Administradores da empresa podem cadastrar um número com DDI e DDD e optar separadamente por alertas de conversas quentes e de novos pedidos pendentes. Cada opção só é salva com número válido. Desativar a opção impede novos envios daquele tipo.
5. Notificações não podem atravessar empresas, revelar credenciais nem enviar novamente após confirmação de entrega. A tela de pedidos mantém a aprovação humana antes de qualquer confirmação ao cliente.

## Verificação

- Testes de permissão e checkout pendente/pago; teste da visibilidade do botão.
- Testes de análise repetida, pedido pendente, decisão seguida de nova solicitação, cotação e mensagem vaga.
- Testes de validação das preferências e envio/ausência de avisos conforme configuração.
- Testes frontend, build, lint e checagens de produção após deploy.
