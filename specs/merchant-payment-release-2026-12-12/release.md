# Verificação de 13/12/2026

## Backend e segurança

297 testes passaram no PostgreSQL pgvector e Redis descartáveis. Oito avisos de transição de URLField. Django check e makemigrations --check --dry-run passaram. Não há alteração de esquema.

- Alta. Eventos de venda eram rejeitados após a gravação. O teste de cartão e Pix executa os callbacks de commit até a publicação de uma invalidação sem valores ou identificação de cliente. O mesmo evento e o estorno repetidos mantêm uma venda e um reembolso.
- Alta. A consulta sem ID não buscava o pagamento. A busca autenticada usa a referência do checkout da empresa e uma segunda consulta valida ID, vendedor, ambiente, moeda, valor e forma. Resultados ambíguos não dão baixa. Casos de pagamento distinto para o mesmo pedido ou de disputa continuam exigindo conciliação humana. A consulta de status requer administrador. A URL de retorno não confirma pagamentos.
- Alta. A aplicação diferencia explicitamente os pagamentos de teste do Mercado Pago e não gera recebimentos, venda ou aviso financeiro de WhatsApp para eles. Testes com respostas simuladas de produção exercitam a gravação no banco isolado. Asaas permanece fora do escopo.
- Média. Upload de logotipo administrativo por empresa com limite de 2 MB, checagem de tipo e assinatura do arquivo pelo validador de mídias, sem SVG, sem indexação e sem envio automático pela IA. A remoção desfaz a associação sem apagar o arquivo. A imagem pública é servida apenas pelo identificador aleatório do pedido.

## Publicação controlada e recuperação

O Neon respondeu SELECT 1 e migrate --check retornou zero. Dump privado crm-pre-orders-20261213-165746.dump, SHA-256 ce68309de13a55afd2e2b47c93b904a63d4294ce8a5a1376c236008484c27539, restauração isolada em pgvector 18 sem rede confirmou 51 tabelas. Os arquivos Compose anteriores são saas-compose-merchant-registration-candidate.yml e front-saas-compose-merchant-registration-candidate.yml no diretório privado de backup. Configuração comparada com os contêineres sem divergências.

Em caso de falha, reaplicar os Compose anteriores da stack afetada, verificar login, CSRF, banco e serviços. Backend anterior sha256:1b6172fc089c1a300a7a2aad10d8109f682041d10c2b5830f2263936d70c16a3 e frontend anterior sha256:ac6d91c605b65f60564ef2b963b38aa8d919ad762e55722b2484bafd23e51c84. Preservar dados, nunca reenviar cobranças de resultado incerto. O serviço de eventos estava ausente na verificação inicial.

O cadastro e os ajustes independem de alterar a chave de ativação de cobranças. O teste externo de compra, webhook vinculado e estorno continua sem evidência, e nenhuma conta comercial de produção estava conectada na verificação. Não substituir credenciais ou aceitar saldo sem decisão do usuário.

## Candidatos

Backend 4a31da2, imagem ARM64 sha256:b1bd1c48a23815f1ac4d14bc5585d0445ba9b3dcce5d13b79298ea08a3e0c5ee. Revisão OCI, configuração, Django check e migrate --check validados no Raspberry. A consulta de uma referência aleatória com a credencial de vendedor de teste retornou 200 e zero pagamentos, como esperado.

Frontend 706e4cd. Os 74 testes passaram. Após completar o objeto de pedido de teste para o TypeScript, os cinco testes focais passaram novamente. ESLint, TypeScript e build Vite passaram. Chromium com dados fictícios em 1300 e 390 px confirmou cópia para a área de transferência, configuração fechada e aberta, e ausência de rolagem horizontal.
