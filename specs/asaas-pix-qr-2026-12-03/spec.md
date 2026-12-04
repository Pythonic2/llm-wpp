# Pix na tela de pagamento

Risco: alto (cobranças, webhook, produção). Complementa `specs/asaas-pix-monthly-2026-12-03`.

## Objetivo

Exibir no Gest Tech o QR Code dinâmico e o código Pix Copia e Cola da cobrança mensal criada no Asaas, com escolha de pagamento clara e acessível. O cliente não deve depender de e-mail nem de uma URL de fatura para pagar.

## Cenários e critérios

1. Na contratação de empresa ou número, a pessoa escolhe cartão ou Pix por controles grandes com estado visível e navegação por teclado.
2. Ao escolher Pix, o navegador abre a página de status do Gest Tech, que consulta a cobrança vinculada à assinatura na API do Asaas e mostra QR e Copia e Cola, valor e instrução de pagamento. Quando a cobrança ainda não existe, mostra espera e tenta novamente sem criar outra cobrança.
3. O endpoint público usa token opaco, valida assinatura, cliente, método, valor e ambiente antes de entregar apenas a instrução de pagamento; não devolve CPF, e-mail, dados completos da cobrança nem chave de API.
4. A tela atualiza status até confirmação do webhook e conciliação independente com o Asaas. Carregar QR ou retornar à página não concede acesso.
5. Novos clientes Pix criados no Asaas têm notificações de cobrança desabilitadas. A confirmação de e-mail do cadastro Gest Tech permanece exigida para o primeiro acesso.
6. Falha ou atraso da API mostra tentativa de nova consulta; não confirma pagamento por suposição.

## Plano e verificação

- Backend: endpoint GET de instrução Pix que consulta assinatura e pagamento verificados; testes de token inválido, cobrança divergente, espera, QR válido, erro do provedor e ausência de concessão de acesso.
- Frontend: substituir select por opções de escolha com foco acessível; mostrar QR, Copia e Cola, espera e erro; testar fluxo Pix e manutenção do cartão.
- Revisão: confirmar que webhook mantém autenticação, conciliação e idempotência; conferir notificação no cadastro do cliente.
- Publicação: saúde Neon/PostgreSQL, migrations, backup recuperável, testes, imagem por digest, verificação da stack e Compose anterior como recuperação. Nenhuma migração destrutiva prevista.
