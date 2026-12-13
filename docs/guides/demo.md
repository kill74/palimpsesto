# Demo em 2 minutos

Um percurso guiado, num só comando, para ver o Palimpsesto a funcionar:
ingerir documentos versionados e fazer perguntas temporais sobre eles.
Todos os documentos desta demonstração são **sintéticos** e vivem em
`examples/` — foram criados apenas para demonstração e teste.

## Pré-requisitos

- **Docker** com o plugin Compose (`docker compose` tem de responder).
- **Python 3.12+** e a CLI instalada no ambiente ativo, por exemplo
  `pip install -e ".[dev]"` (ver [Primeiros passos](getting-started.md)).
- **Ollama**: a CLI no anfitrião ou, em alternativa, o serviço `ollama`
  do Docker Compose, que o script também utiliza. O script descarrega
  `bge-m3` (necessário para as pesquisas) e `qwen2.5:0.5b` (modelo de
  linguagem opcional; sem ele, as respostas recorrem a excertos das
  fontes ou recusam responder).

## Executar

Na raiz do repositório:

```bash
make demo
```

O script `scripts/demo.sh` executa, por esta ordem:

1. Verifica o Docker Compose, o Ollama e a CLI `palimpsesto`.
2. Inicia os serviços `db` e `ollama` e aguarda que a base de dados
   esteja pronta.
3. Aplica as migrações com `make setup-db` (`alembic upgrade head`;
   sem `make`, o script chama o Alembic diretamente).
4. Descarrega os modelos `bge-m3` e `qwen2.5:0.5b`.
5. Ingere os quatro ficheiros sintéticos, com as datas de vigência
   indicadas em `examples/`:

   | Ficheiro | Documento | Vigência | Conteúdo |
   |---|---|---|---|
   | `examples/ferias_v1.md` | Regulamento de Férias v1 | 2023-01-01 a 2024-08-31 | 22 dias úteis |
   | `examples/ferias_v2.md` | Regulamento de Férias v2 | 2024-09-01 a 2025-08-31 | 25 dias úteis |
   | `examples/ferias_v3.md` | Regulamento de Férias v3 | desde 2025-09-01 | 25 dias + acréscimo por antiguidade |
   | `examples/manual_colaborador_v4.md` | Manual do Colaborador v4 | desde 2024-01-01 | continua a indicar 22 dias |

6. Executa os três exemplos da secção seguinte.

A primeira execução pode demorar mais do que o habitual por causa da
descarga dos modelos; as seguintes são mais rápidas.

## O que cada exemplo demonstra

### Pergunta temporal e aviso de contradição

```bash
palimpsesto ask "Quantos dias de férias tem um trabalhador?" --as-of 2025-03-01
```

Demonstra a consulta **temporal** (`as-of`): em 2025-03-01 vigorava o
Regulamento de Férias v2, pelo que a resposta é **25 dias úteis**, com
citação da fonte, da versão e da vigência. Ao mesmo tempo, o Manual do
Colaborador v4 — um documento diferente, também em vigor nessa data —
indica 22 dias: o exemplo foi desenhado para mostrar o **aviso de
possível contradição** entre as duas fontes. Experimente outras datas:
antes de 2024-09-01, a resposta vem da v1 (22 dias) e, desde
2025-09-01, da v3 (25 dias, mais 1 dia por cada 5 anos de antiguidade).

### Diff semântico entre versões

```bash
palimpsesto diff "Regulamento de Férias" --from 1 --to 2 --verbose
```

Demonstra a comparação **semântica** entre versões: a alteração central
é a passagem de **22 para 25 dias úteis** na secção do direito a
férias, apresentada com os detalhes de alinhamento e de resumo que a
opção `--verbose` acrescenta.

### Recusa sem evidência suficiente

```bash
palimpsesto ask "Qual é a política de teletrabalho?"
```

Nenhum dos documentos ingeridos fala de teletrabalho. Em vez de
inventar uma resposta, o Palimpsesto **recusa responder** e assinala
confiança `no_evidence`: sem evidência suficiente nas fontes, não há
resposta.

## Repetir a demo

A ingestão não é idempotente: executar `make demo` uma segunda vez
ingere outra cópia de cada versão e pode duplicar versões na base de
dados. O script avisa antes de ingerir e não apaga nada
automaticamente. Para recomeçar do zero, pare os serviços (ver abaixo),
remova os volumes com `make down-volumes` e volte a executar
`make demo`.

## Parar os serviços

```bash
make down
```

`make down` interrompe os contentores; os dados nos volumes são mantidos.
Para remover também os volumes (base de dados e modelos locais),
utilize `make down-volumes`.

## Sem Docker nem Ollama: playground estático

Se não quiser montar a pilha completa, abra
`examples/playground/index.html` diretamente no navegador. É uma página
estática, sem backend, com respostas pré-gravadas a partir dos mesmos
dados sintéticos de `examples/`: escolha uma data e uma pergunta
predefinida para ver a resposta temporal, o aviso de contradição, a
recusa sem evidência e o diff de 22 para 25 dias.

## Ver também

- [Exemplos](../examples/index.md) — as versões v1, v2 e v3 do Regulamento
  de Férias e o Manual do Colaborador v4 na documentação.
- [Primeiros passos](getting-started.md) — instalação e ambiente local.
- [Resolução de problemas](troubleshooting.md) — quando algo corre mal.
