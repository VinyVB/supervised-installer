# Núcleo de DLM — Inovum

Gerenciamento dinâmico de carga para recarga de veículos elétricos. Este pacote
contém **apenas o núcleo de decisão**: dada a topologia da instalação e uma
fotografia do instante, ele devolve a corrente que cada carregador deve receber.

Protocolos (OCPP, Modbus), persistência e interface **não** estão aqui e serão
construídos em volta — dependendo deste pacote, nunca o contrário.

Documento de arquitetura: [`../docs/arquitetura-dlm-inovum.md`](../docs/arquitetura-dlm-inovum.md).

## Por que o núcleo é puro

`compute_setpoints` não faz I/O. Não lê rede, banco nem relógio — o tempo entra
como parâmetro. A consequência prática é que toda a lógica que decide corrente
elétrica pode ser exercitada aos milhares de cenários por segundo, sem nenhum
hardware ligado. É o que permite verificar invariantes de segurança por
propriedade, em vez de por inspeção.

```python
from dlm import compute_setpoints

allocation = compute_setpoints(
    topology,      # limites, hierarquia e vínculo com medidores (configuração)
    snapshot,      # medições e estado dos carregadores neste instante
    previous_a,    # setpoints do ciclo anterior (banda morta, rampa)
    config,        # amortecimento e obsolescência de medição
    dt_s=1.0,
)

allocation.current_of("cp-A011")            # 16.0
allocation.setpoints["cp-A011"].source      # LimitSource.NODE_PHASE
allocation.setpoints["cp-A011"].detail      # "nó torre-A, fase L1"
```

Cada setpoint carrega **por que** é o que é. Isso não é telemetria opcional: é o
que torna o sistema diagnosticável em campo por quem não escreveu o código.

## Módulos

| Módulo | Responsabilidade |
|---|---|
| `domain` | Tipos imutáveis: topologia, snapshot, alocação |
| `headroom` | Quanta corrente sobra em cada nó, descontada a carga não-recarga |
| `allocator` | Distribuição da margem — water-filling com classes de prioridade |
| `damping` | Banda morta, rampa e dwell time |
| `engine` | `compute_setpoints`, a função pura que amarra tudo |

## O modelo

A instalação é uma **árvore de nós com limites**. Cada nó pode ter medição
própria, e é isso que o torna dinâmico:

```
entrada        medidor · disjuntor geral
 └── torre     medidor · 400 A
      └── andar        · 125 A   ← soma dos medidores dos 4 apartamentos
           └── apto    medidor · 50 A
                └── carregador
```

Um nó **sem** medição só admite limite estático. Um nó com medição desconta a
carga que não é de recarga:

```
carga_não_recarga = medição − Σ corrente medida dos carregadores abaixo
margem            = limite − carga_não_recarga − reserva
```

A alocação respeita simultaneamente todos os nós da raiz até a folha, fase a
fase. Carregadores monofásicos, **bifásicos** (comuns no Brasil) e trifásicos
são modelados explicitamente — um carregador bifásico de 32 A consome 32 A em
*cada* uma das duas fases, e é limitado pela mais apertada.

## Invariantes de segurança

Verificados por teste de propriedade em `tests/test_invariants.py`, contra
topologias e snapshots gerados automaticamente:

| | Invariante |
|---|---|
| I1 | Nenhuma restrição de nó/fase é excedida |
| I2 | ⚠️ Toda corrente é 0 ou está em `[min_a, max_a]` — nunca na faixa proibida |
| I3 | Quem não pede recarga não recebe corrente |
| I4 | Prioridade é respeitada entre carregadores sob as mesmas restrições |
| I5 | Determinismo: mesma entrada, mesma saída |
| I6 | ⚠️ Reduções nunca são adiadas por banda morta, rampa ou dwell |
| I7 | ⚠️ Medição obsoleta degrada para o limite estático, nunca para "sem limite" |
| I8 | Saídas são finitas e margens não-negativas |

**I2, I6 e I7 são invariantes de segurança elétrica.** Quebrá-los não é
regressão de funcionalidade — é risco físico. Não devem ser relaxados sem
revisão do responsável técnico.

A regra que sustenta I6: toda redução é aplicada imediatamente, apenas aumentos
são amortecidos. Disso decorre que a corrente amortecida é sempre menor ou igual
à calculada, logo o amortecimento nunca viola I1. Qualquer "simplificação" que
trate subida e descida do mesmo jeito quebra essa propriedade.

## Limites conhecidos

- **Suspensão é escolhida por heurística gulosa.** Ao faltar margem, o alocador
  suspende candidatos um a um, entre os que ficaram abaixo da corrente mínima.
  Não busca a combinação ótima — isso seria um problema combinatório. Em casos
  raros, suspender um carregador trifásico liberaria mais capacidade do que
  suspender dois monofásicos, e o resultado seria melhor.
- **O núcleo não conhece tempo de resposta do veículo.** Ele decide para o
  instante; a defasagem entre comandar e o carro obedecer (segundos, variando
  por modelo) é tratada nas camadas de fora e no dimensionamento da reserva.
- **Não há limitador de demanda em janela de 15 min** (relevante para
  consumidores do Grupo A). A estrutura acomoda — entraria como mais uma
  restrição por nó — mas não está implementado.

## Desenvolvimento

```bash
pip install -e '.[dev]'
pytest          # invariantes + cenários
mypy            # tipagem estrita
```

O cenário canônico é o condomínio de referência em `tests/test_scenarios.py`:
2 torres × 8 andares × 4 apartamentos, 64 carregadores, 4 níveis de restrição,
com o plano de medição real (67 medidores, andar derivado por soma).
