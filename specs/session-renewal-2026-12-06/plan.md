# Plano

1. Confirmar configurações de sessão e intervalo de renovação sem ler cookies ou dados de usuários.
2. Trocar a rotação de chave no endpoint de renovação pela marcação explícita de sessão modificada, para estender seu prazo.
3. Testar chave estável, cookie renovado, requisição simultânea, logout e sessão inválida.
4. Revisar autenticação, CSRF e recuperação; validar banco, migrations, backup e publicar imagem por digest.

Recuperação: restaurar o digest anterior do backend no Compose versionado ou no snapshot da stack, sem restaurar banco. Não há migration.
