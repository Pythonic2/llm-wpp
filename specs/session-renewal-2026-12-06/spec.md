# Renovação de sessão sem logout acidental

## Problema e evidência

O frontend renova a sessão a cada dez minutos e consulta outras APIs em paralelo. O endpoint de renovação usa `cycle_key()`, que apaga a chave anterior. Uma requisição iniciada com a chave antiga pode receber 401 após a troca e o frontend interpreta qualquer 401 como sessão expirada. Em produção, a validade configurada é de 14 dias; a troca de chave em cada renovação é a hipótese principal para saídas prematuras.

## Atores e regras

- Usuário autenticado deve continuar conectado enquanto a sessão válida é renovada.
- Requisições simultâneas iniciadas antes da renovação continuam autenticadas.
- Login continua criando/rotacionando uma sessão nova; logout continua invalidando a sessão.
- Sessão vencida ou revogada continua exigindo novo login. Sem armazenamento de credenciais no frontend.

## Cenários e critérios

1. Dado um login válido, quando o frontend renova, a API responde 200, mantém a mesma chave de sessão e regrava o cookie com o prazo configurado.
2. Dada uma requisição que começou com a chave anterior à renovação, quando ela termina depois, a chave ainda é válida; a consulta de sessão responde 200.
3. Depois de logout, tanto a chave usada antes quanto depois da renovação deixam de autenticar.
4. Uma sessão realmente vencida ou usuário inativo não é reativado pela renovação.

## Fora do escopo e riscos

Não alterar o prazo de 14 dias, nem o mecanismo de CSRF, senha, membros ou cookies em outros domínios. Risco residual: uma sessão roubada permanece utilizável até logout, expiração ou mudança de senha, como já ocorria entre renovações; preservar `HttpOnly`, `SameSite` e proteção CSRF. A propriedade `Secure` do cookie está desativada no runtime de produção e requer avaliação de configuração de proxy separada.
