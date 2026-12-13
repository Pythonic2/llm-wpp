# Plano

Em 13/12, integrar ao passo 2 a recuperação por referência, a cópia direta, os estados de pagamento, a revisão visual e o upload opcional do logo. Reutilizar a mídia e a chave de marca existentes sem migrar dados. Validar os endpoints e o navegador antes do passo 5. Preservar os digests de 12/12 no rollback e verificar também o serviço de eventos usado pelo frontend.

1. Revisar fluxo publicado e documentação oficial. Resolver meios permitidos com o usuário.
2. Corrigir eventos financeiros e validação do webhook, mantendo contratos e isolamento.
3. Exercitar cartão/Pix até venda, recebimento e dashboard, duplicatas, estornos, entradas malformadas e falhas. Executar callbacks de commit para capturar falhas que os testes transacionais ocultavam.
4. Validar credenciais de teste sem expô-las e preparar compra de teste com webhook real. A ativação depende dessa evidência.
5. Executar regressão, revisão de segurança e checklist de publicação. Revalidar Neon/migrations/backup; publicar commits, fixar imagens e conferir saúde. Registrar recuperação e atualizar documento do Codex remoto.

Referências: documentação Mercado Pago de [exclusão de meios](https://www.mercadopago.com.br/developers/pt/docs/checkout-pro-preferences/additional-settings/payment-methods) e [testes](https://www.mercadopago.com.br/developers/pt/docs/checkout-pro-preferences/integration-test/introduction), consultadas em 12/12/2026.
