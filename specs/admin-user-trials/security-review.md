# Revisão de segurança

- **Autorização:** as ações de usuários só aparecem para superusuários e verificam esse papel no servidor. O Admin de Empresas conserva a mesma restrição.
- **Isolamento:** o usuário precisa ser proprietário de exatamente uma empresa não arquivada. Seleções ambíguas, arquivadas ou sem vínculo de proprietário são ignoradas; o operador deve escolher a empresa diretamente.
- **Cobrança:** a ação reutiliza a operação transacional existente, altera apenas `trial_expires_at` e, para empresa legada, `billing_status`. Não modifica checkouts, assinaturas nem preço.
- **Auditoria e expiração:** cada alteração gera `LogEntry` para a empresa. O acesso é calculado a cada requisição a partir do prazo, sem tarefa assíncrona. Conta inativa permanece inativa.
- **Risco residual:** conceder teste a uma empresa legada converte o acesso permanente em acesso com prazo, comportamento já existente nas ações do Admin de Empresas. O Admin mostra aviso para contas inativas.
