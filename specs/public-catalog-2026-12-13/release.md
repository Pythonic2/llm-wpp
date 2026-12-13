# Entrega da vitrine em 13/12/2026

A vitrine usa links opacos desativados até que um administrador escolha compartilhar. A seleção é validada pelo servidor, que salva a composição e o preço. Uma preferência de pagamento vale 24 horas e não garante a confirmação. A consulta no retorno e o webhook assinado verificam os dados no Mercado Pago. A conta da empresa, a referência da compra, o ambiente, a moeda, o meio e o valor devem coincidir. Somente a confirmação de produção registra a venda, o recebimento e os eventos do painel. Testes não geram receita. Os dados de contato de tentativas reais ficam cifrados antes da baixa. O produto ainda precisa de uma política de retenção para tentativas abandonadas.

## Evidências

- Backend `ee2c8730f883910e09f6f03decea416af56bf7c5` com 312 testes aprovados em PostgreSQL e Redis isolados. Houve oito avisos de depreciação de URLField do Django. A suíte cobriu diferenças de preço, escopo de item, revogação, pagamento repetido, estorno e origem comercial. Respostas do Mercado Pago simuladas.
- Frontend `90fcfdc75f4e3ce3dc05c63e88badcf97bec454d` com 79 testes aprovados, TypeScript, ESLint e build Vite. Chromium em 390 e 1.300 pixels com dados fictícios e rede interceptada. A cópia e o redirecionamento simulado funcionaram para as duas formas de compartilhamento.
- PostgreSQL e Redis saudáveis na verificação. Backup privado `crm-pre-catalog-20261213-172436.dump` com SHA-256 `823e37c4f63f78526a4f7122820b44ad45a95c16978fa11a541087b0a853c678`. Restauração sem rede com 51 tabelas. A migração `saas.0042_public_catalog` acrescentou duas tabelas vazias no ensaio, com 53 ao final e nenhuma migração pendente.
- Imagens ARM64 conferidas pelo identificador da revisão. Backend `sha256:0216bcbaf3d08cf1e5e8556e942d40ee65ae26e2525082dffcf12a05678ca914` e frontend `sha256:0f6bb652ac698e253d47ee59a8583a95af7048fb4d6a972098f52b1face0aa90`. Nenhuma alteração de credenciais ou de habilitação de pagamentos. A liberação financeira depende da compra externa com conta de teste, notificação assinada correspondente e estorno.

Apenas a migração 0042 estava pendente no plano de produção. Foi aplicada à stack saas e a verificação seguinte confirmou a ausência de migrações pendentes.

## Recuperação

Antes da troca, validar o plano restrito à migração 0042. Após aplicar, conferir `migrate --check`, os serviços e o domínio público. Se necessário, voltar os arquivos Compose para as revisões `06d2db44e59df4e116250cf9787710b023c3ab9d` e `04c26436042e7249eb9c6f96a64c9d5fdc4d12dc` com digests `sha256:b1bd1c48a23815f1ac4d14bc5585d0445ba9b3dcce5d13b79298ea08a3e0c5ee` e `sha256:d5441bc917ad74c70b60326440d2680555530573da1ab5d99c8b5d7f991bb77b`. Preservar as tabelas e conciliar transações pendentes. A versão anterior não reconhece os pagamentos da vitrine. Qualquer restauração do banco de produção exige autorização separada.
