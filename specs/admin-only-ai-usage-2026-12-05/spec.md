# Consumo de IA visível apenas ao administrador do sistema

## Objetivo

Restringir chamadas, tokens, finalidade e custo estimado de IA ao superusuário Django (`is_superuser`). Os papéis de empresa `owner`, `admin` e `agent` são usuários comuns para esta informação.

## Cenários e critérios de aceitação

1. O superusuário vê o cartão de consumo nas Configurações e recebe a síntese da empresa consultada pela API.
2. Usuários comuns não veem o cartão nem o item correspondente no guia; uma chamada direta a `ai/usage/` é negada, inclusive para `owner` e `admin` da empresa.
3. O checklist de configuração continua indicando se a IA foi testada, por um booleano da empresa, sem expor contagens, tokens ou custos.
4. O isolamento entre empresas e o comportamento de sessão permanecem válidos.

## Plano e matriz de testes

- Adicionar `is_superuser` somente como sinal de leitura da sessão; exigir superusuário na view de consumo após resolver o acesso à empresa.
- Fornecer `has_ai_preview` no detalhe da empresa para o checklist; remover a consulta de consumo feita por esse componente.
- Testar API com superusuário, proprietário/administrador comum e outro tenant; testar interface para ambos os perfis, incluindo ausência da requisição de métricas para usuário comum.
- Verificar build, lint, testes focados e regressão pertinente; revisar acesso e dados expostos antes da publicação.

## Publicação e recuperação

Confirmar banco, migrations, backup recuperável, digests e testes antes de atualizar as stacks. Fixar os novos digests e verificar os containers e a resposta HTTP. Recuperação por Compose anterior com digest fixo; sem migração de dados.
