# Revisão de segurança

- O texto de WhatsApp é entrada não confiável para a IA. O ID sugerido pelo modelo é tratado como dado e aceito somente se for inteiro positivo de uma mensagem de texto recebida na conversa e empresa atuais.
- Uma resposta inventada ou ausente não cria pedido. A restrição única por conversa e mensagem de origem continua impedindo duplicação concorrente; a transação bloqueia a conversa durante a decisão.
- A IA não aprova pedido nem envia confirmação ao cliente. A decisão humana e as permissões existentes permanecem exigidas.
- Limite: a IA ainda pode classificar incorretamente uma solicitação; a revisão humana continua necessária. Pedidos antigos duplicados não foram alterados.
- Verificação: 191 testes do backend passaram em PostgreSQL temporário local; o container de teste foi encerrado. `manage.py check` e `makemigrations --check --dry-run` passaram. O banco remoto não foi usado.
