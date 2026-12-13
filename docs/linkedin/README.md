# Kit de lançamento para o LinkedIn

Materiais prontos para divulgar o Palimpsesto no LinkedIn, sem exageros:
nada de afirmações sobre clientes, métricas validadas em produção ou
resultados que ainda não existem. O tom é o de um projeto de código
aberto em desenvolvimento ativo à procura de uma empresa piloto.

## O que contém este kit

| Ficheiro | Para que serve |
|---|---|
| `post-pt-PT.md` | Publicação pronta a copiar para o LinkedIn, em português europeu, dirigida a empresas portuguesas (recursos humanos, jurídico e qualidade). |
| `post-en.md` | A mesma publicação em inglês, para audiência internacional de programadores e de produto. |
| `../assets/social-preview.png` | Imagem de partilha do repositório no GitHub (1280 × 640). Ver nota abaixo: tem de ser carregada manualmente nas definições do repositório. |
| `../assets/linkedin-carousel/slide-1.png` … `slide-4.png` | Carrossel 1080 × 1080 em quatro diapositivos: 1 problema, 2 demonstração, 3 como funciona, 4 números e apelo à ação. |
| `../assets/demo.gif` | Demonstração sintética em terminal: resposta `as-of`, aviso de contradição, diff semântico e recusa sem evidência. Usar como alternativa ou complemento ao carrossel. |

## Como publicar no LinkedIn

1. Escolher a versão do texto (`post-pt-PT.md` para empresas em Portugal,
   `post-en.md` para audiência internacional) e copiar o texto a partir
   da linha em branco depois do separador `---`.
2. Criar uma publicação nova. Anexar, por esta ordem:
   - o carrossel de quatro diapositivos (`slide-1.png` a `slide-4.png`),
     como publicação em documento/carrossel; ou
   - a demonstração `docs/assets/demo.gif`, se se preferir um único
     elemento visual em movimento.
3. Publicar.
4. Imediatamente a seguir, adicionar o primeiro comentário com os links
   (o LinkedIn tende a penalizar ligações externas no texto principal).
   Anexar também, se fizer sentido, a imagem `social-preview.png`.

### Primeiro comentário sugerido (português)

```text
Links, para quem quiser explorar:

Repositório: https://github.com/kill74/palimpsesto
README em português europeu (PT-PT): https://github.com/kill74/palimpsesto/blob/main/README.pt-PT.md

Estou à procura de uma empresa piloto com documentos versionados para testar o sistema em ambiente controlado. Mensagens privadas bem-vindas.
```

### First comment (English)

```text
Links for anyone who wants to dig in:

Repository: https://github.com/kill74/palimpsesto
README (English): https://github.com/kill74/palimpsesto/blob/main/README.md
README in European Portuguese (PT-PT): https://github.com/kill74/palimpsesto/blob/main/README.pt-PT.md

I am looking for a pilot company with versioned documents to test the system in a controlled setting. DMs welcome.
```

## Especificações das imagens

| Imagem | Dimensões | Origem |
|---|---|---|
| `docs/assets/social-preview.png` | 1280 × 640 px | Gerada localmente com PIL; fundo escuro `#0B0F14`, tipografia JetBrains Mono. |
| `docs/assets/linkedin-carousel/slide-1.png` … `slide-4.png` | 1080 × 1080 px cada | Geradas localmente com PIL, texto em PT-PT, contraste elevado para leitura em miniatura. |
| `docs/assets/demo.gif` | Conforme a demonstração existente | Ficheiro já presente no repositório; não regenerar sem necessidade. |

No LinkedIn, o carrossel lê-se bem em ecrã de telemóvel se o texto for
curto e com contraste elevado: foi essa a regra seguida nestes
diapositivos.

## Nota: imagem de partilha do GitHub

O GitHub não aceita a imagem de partilha do repositório por commit. É
preciso carregá-la manualmente:

**Settings → General → Social preview → Edit → Upload an image**

Selecionar `docs/assets/social-preview.png` (1280 × 640). Sem este passo
manual, o repositório continua a aparecer nas partilhas com a imagem
predefinida gerada pelo GitHub.

## O que não afirmar nestas publicações

- Não afirmar disponibilidade em produção, clientes reais ou resultados
  validados em contexto real.
- Não apresentar métricas como se tivessem sido medidas em dados reais
  de empresas; os exemplos são sintéticos e identificados como tal.
- Manter sempre o enquadramento honesto: projeto aberto, em
  desenvolvimento ativo, à procura de uma empresa piloto.
