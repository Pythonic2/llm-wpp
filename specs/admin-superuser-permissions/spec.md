# Permissões completas dos superusuários no Django Admin

## Objetivo

Liberar visualização, edição e exclusão dos 35 models de `saas` para superusuários. Não alterar permissões dos usuários staff comuns nem executar exclusões de registros reais. O cadastro de novos registros permanece com as permissões atuais.

## Cenários e critérios de aceitação

1. Superusuário vê todos os models do app no índice e recebe `view`, `change` e `delete` em cada `ModelAdmin`.
2. Models financeiros, operacionais e de integração antes somente para consulta exibem formulário editável e confirmação de exclusão ao superusuário. Campos automáticos ou explicitamente protegidos por invariantes continuam protegidos.
3. Um staff comum não consegue editar nem excluir dados globais de cobrança, integração, plano, revisão ou histórico. As regras de escopo por empresa continuam aplicadas aos outros models.
4. Alterações e exclusões seguem os formulários, validações, restrições `PROTECT` e log padrão do Django Admin. Nenhum registro é excluído ou editado durante a publicação.

## Plano e matriz de testes

| Risco | Verificação | Recuperação |
| --- | --- | --- |
| Staff ganhar acesso global | Teste das permissões dos 35 models e POST/GET forjados de staff | Restaurar imagem backend anterior |
| Superusuário ainda sem edição/exclusão | Teste de formulário real e tela de confirmação; inspeção de permissões em execução | Restaurar imagem anterior ou corrigir `ModelAdmin` |
| Dados de cobrança inconsistentes após edição manual | Manter validações e log do Admin; não alterar dados reais no deploy | Revisar log do Admin e recuperar do backup conforme o caso |
| Exclusão em cascata | Django exibe confirmação e aplica `PROTECT` do modelo; nenhum teste ou deploy apaga dados reais | Recuperação somente com backup e plano específico |

## Publicação

Deploy autorizado pelo usuário apenas no Raspberry. Criar imagem backend local sobre a versão em execução, validar `manage.py check` e testes, guardar Compose anterior, recriar backend/worker/agendador, verificar Admin e HTTP. Frontend e banco não precisam de alteração. Nenhum push ou migration faz parte desta publicação.

## Revisão de segurança e execução (18/11/2026)

- Os 35 models de `saas` concedem `view`, `change` e `delete` a superusuários. Classes de dados financeiros e operacionais, versão de plano e revisão de unidade seguem inacessíveis a staff comum mesmo com permissões Django concedidas diretamente. Exclusão de empresa também continua restrita a superusuários.
- Edição e exclusão de um checkout foram exercitadas somente no banco de testes. Os modelos reais não foram modificados. Alterações futuras de cobrança e trilha de auditoria por superusuários podem afetar integridade histórica; o Django Admin registra operações, aplica confirmação de exclusão e restrições do banco, mas não substitui aprovação operacional para essas alterações.
- Suíte backend: 158 passaram, 1 ignorado, 1 teste legado dependente de PostgreSQL excluído no ambiente SQLite. Após ampliar a verificação de staff, 23 passaram e 1 foi ignorado na suíte focada. `manage.py check` passou localmente e na imagem de produção.
- Imagem `llm-wpp:pi-admin-perms-20261118` criada sobre `llm-wpp:pi-full-20261118`. A comparação de Compose confirmou que somente a imagem backend mudou. Backend, worker e agendador foram recriados, sem migration. Em execução: 35 permissões verificadas, Admin HTTP 200, `/numbers` HTTP 200, Celery respondeu `pong`, serviços sem reinicialização. Arquivo da stack no Portainer conferido por hash.
- Recuperação: voltar o Compose salvo em `/home/pi/llm-wpp-admin-perms-20261118/backend-stack/docker-compose.previous.yml` e recriar os três serviços com a imagem `llm-wpp:pi-full-20261118`. Nenhum push foi feito; uma sincronização futura a partir do repositório remoto pode substituir a configuração atual.
