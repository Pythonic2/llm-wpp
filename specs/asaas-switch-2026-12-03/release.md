# Estado da publicação Asaas — 03/12/2026

## Preparado

- Backend commit local `91ccc0b`; frontend commit local `8cc6d1a`. Nenhum push ou deploy desta alteração foi feito até este registro.
- Backend: 209 testes passaram no PostgreSQL local; testes direcionados adicionais da transição passaram. `manage.py check`, `makemigrations --check --dry-run` e `docker compose -f docker-compose.yml config -q` passaram.
- Frontend: 54 testes passaram e a build de produção passou.
- Neon respondeu a `SELECT 1`; última migration aplicada `saas.0033_order_notification_preference`; nova migration `0034` é aditiva.
- Backup `gesttech-asaas-prechange-20261203.dump` em `/home/pi/gesttech-release-20261127/backup/`, tamanho 581636 bytes, SHA-256 `7945cbb17c3cfdc77ed0c676cd14c5497a8352e39e40ed378d7ab57681c36bd0`, permissão 600. Arquivo passou por `pg_restore --list` e leitura completa.
- Imagem atual do backend: `ghcr.io/pythonic2/llm-wpp@sha256:242d5b52ecf242d288c4e78f35f6128b58da946c40a7375bd6d8edd1d504248c`. Backend, worker, scheduler e Redis estavam ativos na última conferência.

## Gates pendentes

1. O usuário precisa preencher `ASAAS_API_KEY` e `ASAAS_WEBHOOK_AUTH_TOKEN` no `.env` privado e enviar as cinco variáveis Asaas ao Portainer; as existentes na stack estão vazias ou em sandbox. A revisão automática bloqueou o uso direto do token enviado no chat em um comando, por exposição no histórico da ferramenta.
2. Com variáveis privadas presentes, consultar por GET aprovação da conta, webhook no destino informado, token igual ao ambiente privado e eventos necessários. Criar ou atualizar o webhook somente depois de revisar a configuração existente.
3. Executar migration 0034, publicar backend e frontend por digest fixo, verificar rotas, filas, saúde dos containers e checkout com cliente simulado ou teste controlado sem cobrança real.
4. A limpeza dos quatro checkouts Mercado Pago segue pendente: provedor retornou `pending` para todos e zero pagamentos por referência; cancelamento da primeira assinatura via API recebeu HTTP 400. Nenhum registro foi apagado.

## Recuperação

Antes de alterar Compose, guardar cópia privada da versão atual no Raspberry. Se a nova imagem falhar, voltar os digests de backend, worker e frontend aos anteriores e conferir saúde das stacks. A migration 0034 adiciona campos e pode permanecer aplicada; não a reverter com checkouts Asaas existentes. O backup acima permite recuperação de dados, mas restauração depende de autorização específica. Se um checkout Asaas for criado após a virada, conciliá-lo no provedor antes de qualquer retorno de imagem.
