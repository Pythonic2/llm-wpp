# Arquivos de conhecimento acessíveis ao worker

## Fatos e objetivo

- O backend e o agendador da stack `saas` montam o volume `media_data` em `/app/media`; o worker não o monta.
- O arquivo relatado existe no backend e está ausente no worker. A tarefa `process_document` lê o `FileField` no worker, portanto falha com `FileNotFoundError` antes de gerar os trechos e embeddings.
- O backend do teste gratuito já usa a imagem nova; o frontend ainda executa a imagem anterior, embora o Compose versionado aponte para o digest novo.
- Objetivo: compartilhar o mesmo volume com o worker, recuperar o processamento do documento afetado e concluir a publicação visual pendente, sem alterar dados ou credenciais além do reprocessamento solicitado.

## Critérios de aceitação

1. O Compose expandido mostra `media_data:/app/media` para backend, worker e agendador, sem mudar outras variáveis ou serviços. Verificação: `docker compose config` e diff.
2. Após recriar o worker, os três serviços enxergam o mesmo volume e o arquivo relatado é legível pelo worker. Verificação: `docker inspect`, `test -f` e leitura local sem imprimir conteúdo.
3. O documento afetado sai de `failed` e termina em `ready` após uma única nova tentativa, ou o impedimento é informado sem alterar outros documentos. Verificação: estado no banco e fila.
4. O frontend executa o digest fixado em `main`, com página inicial e formulário de sete dias visíveis, sem cartão. Verificação: digest/label, HTTP e interface pública.
5. PostgreSQL/Neon, migrations, backup recuperável e containers seguem saudáveis. Verificação: gates read-only antes e depois; plano de retorno preservado.

## Segurança e recuperação

- O volume é o mesmo da stack `saas`; não há compartilhamento entre stacks ou alteração de permissões de usuários.
- O arquivo não será impresso, copiado para fora do Raspberry nem exposto em logs de diagnóstico.
- O Compose anterior e os digests atuais serão preservados. Reverter o worker/frontend pelos Compose anteriores não altera o banco; um documento reprocessado pode permanecer `ready`.
