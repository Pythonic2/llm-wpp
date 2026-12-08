# Revisão de segurança

- O fallback usa apenas mensagens recebidas da própria empresa e conversa. A unidade ativa também é filtrada pela empresa; não há escolha automática de item, preço ou pagamento.
- O pedido permanece pendente e não pode ser aprovado com `items=[]`; a seleção de item segue a autorização existente na API.
- A origem fica vinculada à mensagem e à restrição única do banco; a análise segura a linha da conversa em transação, evitando dois pedidos simultâneos do mesmo episódio.
- As observações incluem texto enviado pelo cliente e são expostas apenas no fluxo de pedidos autorizado; não são escritas em logs. Alertas existentes dependem da configuração da empresa.
- O resumo atualizado pela IA pode conter imprecisões; as observações preservam o texto do cliente para conferência, e o pedido não é aprovado automaticamente.
- Risco residual: um texto posterior com dois termos pode ser considerado detalhe mesmo se não for uma escolha de produto. O resultado é somente um pedido pendente para revisão humana. Os testes integrados passaram em PostgreSQL/pgvector local isolado.
