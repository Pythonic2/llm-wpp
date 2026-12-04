# Teste gratuito público e atualização visual

## Objetivo e fatos observados

- A página pública atual envia o cadastro diretamente a um checkout Asaas. A empresa fica pendente e o usuário inativo até pagamento e confirmação de e-mail.
- O backend já usa `Company.trial_expires_at` para liberar acesso temporário e bloquear o acesso após o prazo, sem alterar assinaturas.
- O teste público será de sete dias corridos desde o envio do cadastro, sem cartão, Pix ou checkout. A confirmação do e-mail continua obrigatória para entrar.
- Os preços mensais e a contratação paga existentes permanecem disponíveis após o teste. Não há cobrança automática no término.

## Cenários e critérios de aceitação

1. Dado um visitante, quando informa nome, empresa, e-mail e senha válidos na página inicial, então recebe instruções de confirmação por e-mail e é criada uma única empresa com teste até sete dias após o cadastro, sem checkout Asaas. Verificar em teste de API e de interface.
2. Antes da confirmação do e-mail, a conta não consegue entrar. Após confirmar, consegue entrar enquanto o teste estiver válido. Verificar em teste de API.
3. Após o prazo, a empresa deixa de ser acessível, sem gerar cobrança. Verificar em teste de acesso.
4. E-mail existente, entrada inválida e submissões repetidas não concedem novo teste. Verificar em testes de API; manter throttling e CSRF.
5. A página inicial comunica claramente sete dias, ausência de cartão e ausência de cobrança automática; o formulário funciona em desktop e mobile, com estados de envio, sucesso e erro. Verificar em testes de interface e build.
6. A interface pública e os componentes globais do CRM ganham contraste, cor, escala e foco visível, preservando lilás e azul. Verificar por inspeção visual e testes existentes.

## Segurança, limites e recuperação

- Mutação pública protegida por CSRF e throttle existentes. Senha segue validação Django; resposta não contém segredo. O cadastro não envia dados ao Asaas.
- O limite por e-mail evita reutilização simples; abuso com e-mails diferentes continua sujeito ao throttle e à confirmação de caixa postal.
- O prazo começa no cadastro; atraso na confirmação reduz o tempo útil. A interface deve informar isso.
- Reversão de código: versões anteriores podem continuar lendo `trial_expires_at`; empresas criadas no teste permanecem no banco e expiram naturalmente.
