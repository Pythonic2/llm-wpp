# Uma empresa por segmento e número

## Decisão do usuário
Não oferecer atividades/unidades internas nem números avulsos. O plano inicial (R$ 149,90/mês) inclui uma empresa e um número; cada nova empresa (R$ 89,90/mês) inclui seu próprio número. Dados históricos das unidades existentes permanecem acessíveis pela empresa, sem seletor de unidade.

## Critérios e testes
- A interface direciona novas necessidades de segmento/número para **Adicionar empresa**; não mostra seletor de atividade. Teste React.
- APIs deixam de iniciar novas compras de unidade e número avulso; assinaturas históricas e registros existentes não são apagados. Teste de rotas e auditoria de banco.
- Empresas legadas podem conectar o primeiro número, mas não cadastrar novos números na mesma empresa. Teste de quota.
- Bases e mídias exibem aviso de que misturar segmentos no mesmo número prejudica a IA. Teste React.
- Permissões de proprietário e isolamento entre empresas permanecem no checkout de empresa adicional. Regressão de cobrança.

## Recuperação
Mudança sem migration. Reverter as imagens por digest se necessário; manter dados e assinaturas históricos.
