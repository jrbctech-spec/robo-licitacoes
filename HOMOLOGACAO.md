# Homologação da demonstração do Robô de Licitações

Validação iniciada em 7 de dezembro de 2026 a partir de `eda4226`.

- A consulta do PNCP aceitou uma resposta simulada e pediu ordenação decrescente por data.
- O leitor extraiu texto de um PDF fictício gerado localmente.
- O DNS impediu a busca ao vivo e o download de um edital público pelo aplicativo. O Tk não conseguiu conectar ao display de testes. A organização dos resultados na interface ficou pendente.
- Nenhum lance foi enviado.

## Demonstração desktop

Abra o aplicativo com um perfil temporário, desative notificações e aponte a persistência para um Supabase de homologação. Busque por termo, modalidade e período. Registre o identificador de um edital público, abra seu PDF oficial no PNCP e compare os campos extraídos com o original. Classifique a oportunidade, reabra a lista e confirme persistência e ordenação. Se o fluxo incluir lances, use somente a simulação com dados fictícios e sem sessão no Compras.gov.br.

## Possível versão web

O botão institucional agenda uma demonstração do aplicativo desktop. Uma versão web exigiria separar a consulta e a leitura de PDFs da interface Tk, criar API autenticada e interface web, isolar dados e arquivos por cliente e definir processamento assíncrono, limites, observabilidade e implantação. A primeira versão pode oferecer busca, leitura e organização sem integração de lances. Mantenha essa evolução neste repositório.
