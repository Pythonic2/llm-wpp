# Plano e testes

1. Confirmar saúde do Neon, migrations, backup e digests; salvar Compose atual.
2. Adicionar somente `media_data:/app/media` ao worker no Compose versionado. Validar configuração expandida e comparação privada das variáveis com os containers atuais.
3. Publicar o pin de Compose em `main`, aguardar a sincronização GitOps ou aplicar o candidato validado de modo controlado.
4. Conferir montagem e leitura no worker. Reenfileirar somente o documento indicado se ainda estiver `failed`; acompanhar o resultado e relatar qualquer novo erro.
5. Atualizar o frontend ao digest já publicado e validar HTTP, conteúdo visível e estado dos containers.

Matriz: configuração (Compose); isolamento (mount da stack); operação (arquivo visível e tarefa); regressão (testes de API/serviços pertinentes e frontend já validado); recuperação (Compose anterior e backup).

## Pontos de recuperação preparados

- Compose backend anterior: `/home/pi/gesttech-release-20261127/backup/saas-compose-pre-media-fix-20261205.yml`.
- Compose frontend anterior: `/home/pi/gesttech-release-20261127/backup/front-saas-compose-pre-ux-20261205.yml`.
- Dump privado: `/home/pi/gesttech-release-20261127/backup/crm-pre-knowledge-media-20261205.dump`, SHA-256 `94df40f5fe54cdc69cc04f0a297a22f6088b299bcc335447550b795eb671f219`; catálogo e leitura integral válidos.
