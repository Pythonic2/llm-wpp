# Revisão de segurança

- O webhook `/pag` aceita apenas POST com corpo limitado, assinatura HMAC válida, janela temporal e ID de requisição. O corpo não concede acesso: a assinatura e o pagamento aprovado são verificados na API do Mercado Pago. Eventos repetidos são deduplicados.
- A criação de checkout registra tentativa antes da chamada externa. Timeout ambíguo mantém revisão para evitar assinatura duplicada.
- Compras extras exigem proprietário autenticado; limites e vínculos de número são aplicados no servidor por empresa.
- Modo de teste público fica bloqueado por padrão e pagamentos de teste não dão acesso na configuração de produção.
- A exclusão de empresa exige permissão `delete_company`, papel ADMIN/OWNER na empresa e ausência de assinatura externa pendente, em revisão ou paga. O Admin confirma a cascata e não oferece exclusão em lote.
- A migração destrutiva falha se encontrar checkout antigo pago ou com assinatura vinculada. Backup validado é necessário para eventual recuperação. Campos antigos de documentos e endereço de cobrança são removidos.
- Risco residual: a integração Mercado Pago foi exercitada com respostas simuladas. Falta validação ponta a ponta com credenciais de produção; o domínio público não pode habilitar cobrança de teste como substituta.

## Número adicional na mesma empresa — 30/11/2026

- A rota de compra exige sessão e papel de proprietário **na empresa indicada pela URL**, ou superusuário para suporte administrativo. O servidor escolhe a unidade padrão; um ID de unidade fornecido pelo cliente é rejeitado. A chave idempotente inclui a empresa e não pode ser reutilizada para outro tenant.
- A assinatura começa pendente. Só uma confirmação de pagamento aprovada, consultada diretamente na API do Mercado Pago pelo fluxo de conciliação existente, acrescenta uma vaga. O retorno do navegador não altera a capacidade.
- A capacidade limita números cadastrados, inclusive inativos; cadastro manual, Meta e reativação passam pela verificação no servidor. Uma assinatura revogada deixa de autorizar o número excedente. A migração aditiva fixa a capacidade já cadastrada das empresas legadas, sem apagar números.
- A configuração de produção e o login foram verificados sem criar cobrança real. A validação integral do pagamento ainda exige uma compra real controlada; não presumir aprovação a partir do modo de ambiente ou do prefixo do token.
