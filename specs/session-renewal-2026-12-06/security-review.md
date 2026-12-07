# Revisão de segurança

## Superfície e limites

O endpoint `POST /api/v1/auth/refresh/` exige sessão autenticada e mantém a proteção CSRF de `SessionAuthentication`. A alteração apenas marca a sessão como modificada para renovar seu vencimento; não aceita entrada, não altera papéis e não divulga o identificador de sessão. Login continua usando a rotação normal do Django para impedir fixação, e logout continua revogando a chave. O frontend conserva o cookie `HttpOnly` gerenciado pelo servidor.

## Evidência de regressão

- Renovação mantém a chave atual, regrava o cookie com o prazo configurado e uma requisição simultânea autenticada continua válida.
- Logout invalida essa chave para ambos os clientes; sessão vencida não é reativada.
- Testes de autenticação, equipe, cadastro público e convite passaram com a mudança.

## Achado de configuração separado

O runtime consultado em 06/12/2026 informa `SESSION_COOKIE_SECURE=False`, apesar do README recomendar `true` em produção. Isso permite que o navegador envie o cookie também em HTTP, caso a origem seja acessível nesse protocolo. Não causa a expiração relatada e não foi alterado nesta correção, pois depende da configuração de proxy/Portainer e da validação do acesso HTTPS. Deve ser corrigido em uma atualização de segurança específica.

## Risco residual

Uma sessão ainda pode expirar após 14 dias sem renovação ou ser encerrada por logout, troca de senha e revogação. A causa de cada saída individual não foi observada em logs de navegador; a corrida da rotação é sustentada pelo código, pelo intervalo de dez minutos e por teste de requisição simultânea.
