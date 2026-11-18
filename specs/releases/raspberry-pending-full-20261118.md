# Publicação das modificações pendentes no Raspberry — 18/11/2026

## Escopo autorizado

O usuário pediu analisar todas as modificações locais e fazer deploy no Raspberry. Backend: revisão `7540589` mais correção local da rota de configuração do Embedded Signup; migrations `0020` a `0022` para teste/arquivo de empresas, unidades de negócio e preços versionados. Frontend: seleção/gestão de unidades, consultas de preço público, filtros comercial/financeiro e confirmações visuais. O Compose mantém os IDs públicos Meta e a chave privada montada. Cloud Run e GitHub ficam fora do escopo.

## Critérios de aceitação e testes

1. PostgreSQL de ensaio restaura cópia consistente do schema `crm`; migrations `0020`–`0022` preservam contagens, criam uma unidade padrão por empresa e atribuem plano antigo às existentes.
2. Criação concorrente de duas unidades adicionais não supera o limite do plano. Versão antiga retém adicional de R$ 49,90; nova versão usa R$ 30,00. Checkouts existentes mantêm valor gravado.
3. Backend e worker novos respeitam empresa e unidade nas APIs, RAG, mídia, vendas e relatórios. Superusuário vê todos os models; staff comum não ganha acesso global.
4. Frontend mostra seleção de unidade, preço da API e diálogo de confirmação sem `window.confirm`; build e testes passam.
5. Embedded Signup mantém quatro configurações efetivas, sem expor segredos. HTTP local e público, Celery e endpoint público de preços respondem após o deploy.

## Plano de publicação e recuperação

1. Guardar backup privado do schema e cópias dos dois Compose e ambientes atuais. Validar imagem nova, sintaxe Compose e segredos efetivos sem imprimir valores.
2. Parar backend, worker e agendador durante a migração para impedir gravações antigas sem unidade. Aplicar migrations com a imagem nova e variáveis mínimas; Redis permanece ativo.
3. Verificar contagens e vínculo de plano/unidade. Recriar os três serviços backend; aguardar HTTP 200 e Celery. Recriar frontend depois.
4. Alinhar os arquivos Compose ativos e cópias Portainer às imagens locais; não fazer push. Conferir serviços, Admin, tela de números e preços.
5. Se a imagem falhar, restaurar Compose e tags anteriores. As migrations são aditivas; não executar reversão destrutiva. Após criação de duas unidades em uma empresa, código antigo da IA não deve voltar a processá-la sem suspender respostas automáticas ou restabelecer o isolamento. O dump privado permite recuperação de dados mediante plano específico, sem restauração automática.

## Evidências antes da publicação

- SQLite isolado: 158 testes backend passaram, 1 ignorado, 1 teste de migração incompatível com SQLite excluído; frontend: 38 testes passaram, build passou; `makemigrations --check --dry-run` sem alterações.
- Cópia privada do schema ativo no Raspberry: 402.560 bytes, 399 entradas de arquivo. PostgreSQL 18 com pgvector em `crm`: migrations `0020`–`0022` aplicadas. Contagens antes/depois iguais para 7 empresas, 2 números, 1 base, 1 item de catálogo, 7 mídias, 19 conversas, 8 pedidos e 1 venda. Sete unidades padrão, nenhum registro sem unidade/plano.
- Ensaio de concorrência em PostgreSQL: uma de duas criações simultâneas aceita, outra recusada; preços das versões 1/2 verificados.

## Revisão de segurança

- As APIs novas validam empresa e unidade no servidor; testes de isolamento de tenant, permissões Admin, cobrança e webhook integram a suíte backend. Preferência de unidade no navegador não é fonte de autorização.
- Nenhuma credencial é copiada para o Git ou impressa. A chave Fernet e os segredos existentes continuam montados em `/app/.env`; a migração usa somente variáveis de banco. O valor de `ASAAS_API_KEY` contém `$`, então o Compose deve receber variáveis via ambiente do processo para evitar interpolação e exposição em aviso.
- A configuração Asaas efetiva está em produção. A publicação altera preços somente para novas contratações; valores de checkouts existentes permanecem gravados. Não será iniciado checkout real como teste.

## Resultado

- Backup final do schema `crm` foi gerado com backend, worker e agendador parados e verificado antes de aplicar migrations. Arquivos privados estão em `/home/pi/llm-wpp-full-release-20261118/private-db-backup` (permissões restritas); a cópia temporária PostgreSQL de ensaio e suas credenciais foram removidas após o deploy.
- Migrations `0020`, `0021` e `0022` aplicadas no banco ativo. Checagem posterior confirmou contagens anteriores, 7 unidades padrão, nenhum registro antigo sem unidade/plano e preços versionados. Nenhuma migration anterior foi revertida.
- Backend, worker e agendador executam `llm-wpp:pi-full-20261118`; frontend executa `llm-wpp-frontend:pi-full-20261118`. Imagens foram construídas localmente no Raspberry, sem registry. Redis permaneceu saudável.
- Admin em execução lista 35/35 models de `saas` para superusuário e 0 para staff sem permissões. As quatro configurações do Embedded Signup estão presentes. A API pública retornou R$ 249,90 para primeira empresa, R$ 199,90 para adicional, R$ 30,00 para número adicional, limite de 2 unidades e 2 números.
- Backend e frontend responderam HTTP 200 localmente; `/numbers` respondeu HTTP 200 publicamente. Celery respondeu `pong`. Não houve traceback nem linha de erro nos logs recentes dos quatro containers. O navegador autenticado foi redirecionado para seleção de empresa, então uma tela interna não foi validada visualmente. Nenhum checkout real ou vínculo Meta foi iniciado.
- Compose ativo e cópias das stacks Portainer 203 e 205 foram alinhados às imagens executadas e conferidos por comparação de arquivos. A origem GitOps remota não recebeu push; sincronização futura pode reverter tags locais. As imagens e Compose anteriores estão preservados para recuperação.
