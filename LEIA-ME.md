# Robô de Ofertas 3D — guia de instalação

O que ele faz sozinho, toda hora, das 7h às 22h:

1. Pesquisa no **Mercado Livre** (e na **Shopee**, quando você tiver acesso) filamentos, resinas, impressoras, secadoras, colas, tintas, pincéis, aerógrafos, canetas acrílicas, sacos a vácuo, mesas, cadeiras e ferramentas.
2. Guarda o preço de cada produto todo dia. Assim ele sabe quando uma oferta é **de verdade** e quando o "de R$ 300 por R$ 150" é falso.
3. Escolhe até 3 ofertas por hora, de categorias diferentes, sem repetir o mesmo produto por 4 dias.
4. Coloca **o seu link de afiliado** e o cupom, se houver.
5. Posta no seu **canal do Telegram** com foto, preço, desconto e dois botões:
   **🛒 Ver oferta** e **📲 Mandar no WhatsApp**. Você aperta o segundo, escolhe o grupo e envia.
6. Uma vez por dia, ao meio-dia, posta os **cupons do dia**.

Custo: R$ 0 (GitHub Actions grátis e Telegram grátis).

---

## Passo 1 — Canal e robô no Telegram (5 min)

1. No Telegram, crie um **Canal** público (ex.: `@ofertas3dbr`).
2. Abra o **@BotFather**, mande `/newbot`, dê um nome e copie o **token** (algo como `7123456789:AAH...`).
3. Entre no canal, vá em **Administradores** e adicione o robô com permissão de **postar mensagens**.
4. Guarde:
   - `TELEGRAM_TOKEN` = o token do BotFather
   - `TELEGRAM_CHAT_ID` = `@ofertas3dbr` (o @ do seu canal)

## Passo 2 — Seu código de afiliado do Mercado Livre (3 min)

1. Entre no painel de afiliados e gere um link de qualquer produto (**Ferramentas → Gerador de link**).
2. Abra esse link numa **aba anônima** e olhe o endereço final na barra do navegador.
3. Procure `matt_word=XXXX` e `matt_tool=NNNN`. Guarde:
   - `ML_MATT_WORD` = o que vem depois de `matt_word=`
   - `ML_MATT_TOOL` = o número depois de `matt_tool=`

> Se o link final não tiver `matt_word`, me mande o link do jeito que aparece que eu ajusto o robô para o formato da sua conta.

## Passo 3 — Colocar o robô no GitHub (10 min)

1. Crie uma conta em **github.com**.
2. Clique em **New repository**, dê o nome `ofertas3d`. Pode deixar **Public**: as senhas ficam guardadas à parte e ninguém vê, e repositório público tem minutos ilimitados. Se preferir **Private**, os 2.000 minutos grátis por mês devem dar, mas no limite.
3. Na página do repositório: **Add file → Upload files**, arraste **todos os arquivos desta pasta**, inclusive a pasta `.github`, e clique em **Commit changes**.
   - Se a pasta `.github` não subir (o Windows esconde pastas que começam com ponto): use **Add file → Create new file**, digite o nome `.github/workflows/ofertas.yml` e cole o conteúdo desse arquivo.
4. Vá em **Settings → Secrets and variables → Actions → New repository secret** e crie um por um:

| Nome | Valor |
|---|---|
| `TELEGRAM_TOKEN` | token do BotFather |
| `TELEGRAM_CHAT_ID` | @ do canal |
| `ML_MATT_WORD` | do passo 2 |
| `ML_MATT_TOOL` | do passo 2 |

5. Vá em **Settings → Actions → General → Workflow permissions**, marque **Read and write permissions** e salve. É o que deixa o robô guardar o histórico de preços.

## Passo 4 — Primeiro teste

1. Aba **Actions → Robô de Ofertas 3D → Run workflow**, marque **Modo teste** e clique em **Run**.
2. Abra a execução e veja o passo **Buscar e postar ofertas**. Ali aparece quantos produtos ele achou e as mensagens que postaria.
3. Se estiver tudo certo, rode de novo **sem** o modo teste. As ofertas aparecem no canal.

A partir daí ele roda sozinho toda hora.

## Passo 5 — Grupo do WhatsApp

1. No seu WhatsApp Business, crie o grupo (ou uma **Comunidade**, que aceita muito mais gente e tem um canal de avisos só para admins).
2. Divulgue o link do grupo **e** o link do canal do Telegram. Quem estiver no Telegram recebe tudo na hora, automático.
3. Quando chegar oferta no Telegram, aperte **📲 Mandar no WhatsApp**, escolha o grupo e envie. São 2 toques por oferta.

---

## No dia a dia (tudo pelo GitHub, dá pra fazer no celular)

- **Cupons**: edite `cupons.yaml` e cole o código, a loja e a validade. O robô coloca o cupom nas ofertas certas e tira sozinho quando vence.
- **Amazon, TikTok Shop ou qualquer link**: edite `ofertas_manuais.yaml` e cole título, preço e link. Ele posta na próxima hora, no mesmo formato.
- **Mudar o que ele procura**: em `config.yaml` dá para ajustar termos de busca, palavras proibidas, desconto mínimo, quantas ofertas por hora e o horário de silêncio.

## Para depois (opcional)

- **Shopee Afiliados**: inscreva-se em affiliate.shopee.com.br (a aprovação leva alguns dias). Depois, em **Open API**, pegue o App ID e o Secret e crie os segredos `SHOPEE_APP_ID` e `SHOPEE_SECRET`. A Shopee passa a entrar sozinha.
- **API oficial do Mercado Livre**: se um dia o robô começar a mostrar "0 produtos encontrados", é sinal de que o Mercado Livre bloqueou a leitura da página. Crie um aplicativo em developers.mercadolivre.com.br e coloque `ML_CLIENT_ID` e `ML_CLIENT_SECRET` nos segredos.

## Regras importantes

- O Mercado Livre exige que post com link de afiliado **avise que é publicidade**. Por isso toda mensagem sai com `#publi`. Não tire.
- Não use número automatizado "pirata" no WhatsApp para postar sozinho. A Meta bane o número. O botão de 2 toques é o caminho seguro.
