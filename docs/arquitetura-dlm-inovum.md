# Arquitetura — Sistema de DLM Inovum

**Status:** Rascunho para revisão · **Versão:** 0.1 · **Data:** 2026-08-11

Documento de arquitetura para o software proprietário de *Dynamic Load Management*
(gerenciamento dinâmico de carga) da Inovum, com paridade funcional de referência
no cFos Charging Manager, adaptado ao mercado brasileiro.

---

## 0. Como ler este documento

As seções 1–5 fixam **o quê** e **por quê** (escopo, premissas, decisões). As seções
6–16 detalham **como**. A seção 17 traz o roadmap, a 18 os riscos e a **19 lista o que
ainda precisa de decisão de vocês** — comece pela 19 se quiser ir direto ao que falta.

Marcações usadas:
- 🔴 **Bloqueante** — precisa ser resolvido antes de avançar de fase.
- 🟡 **Decisão pendente** — tem default proposto, mas merece confirmação.
- ⚠️ **Risco de segurança elétrica** — trata de comportamento que, se errado, gera risco físico.

---

## 1. Sumário executivo

O produto é um **orquestrador local de carga** que roda em um PC fanless com Ubuntu
Server, dentro de contêineres Docker, na instalação do cliente. Ele fica *entre* o
medidor do ponto de conexão e os carregadores de terceiros, e ajusta continuamente a
corrente de recarga para que a instalação nunca ultrapasse seus limites elétricos.

Três definições estruturais:

1. **Não estamos construindo um carregador.** Estamos construindo o cérebro que comanda
   carregadores de terceiros via protocolos abertos (OCPP, Modbus). Isso reduz
   drasticamente o escopo em relação a um stack de firmware de EVSE.
2. **Monólito modular em Python assíncrono**, não microserviços. Um processo, módulos
   internos bem separados. (Ver [ADR-02](#adr-02--monólito-modular-não-microserviços) —
   isso corrige o desenho preliminar de múltiplos contêineres.)
3. **Simuladores de carregador e de medidor são entregáveis de primeira classe**, não
   ferramentas acessórias. Como não haverá revisão humana de engenharia, a suíte de testes
   automatizados é o substituto do revisor. Ver [seção 15](#15-estratégia-de-testes-e-qualidade).

---

## 2. Contexto de negócio e âncora normativa

### 2.1 O gancho normativo: NBR 17019:2022

A ABNT NBR 17019:2022 (*Instalações elétricas de baixa tensão — Requisitos para
instalações em locais especiais — Alimentação de veículos elétricos*) determina que o
**fator de demanda do circuito que alimenta um ponto de recarga seja igual a 1** — ou seja,
o projeto deve dimensionar a instalação assumindo todos os carregadores em corrente máxima
simultaneamente. O mesmo vale para o quadro que alimenta várias estações.

A exceção é o ponto central do nosso produto: essa exigência cai **quando há controle de
recarga / gerenciamento de demanda instalado**. Nesse caso, considera-se a demanda
gerenciada pelo equipamento.

Isso significa que o software não é uma conveniência — é o que **viabiliza economicamente**
a instalação. Sem DLM, um prédio com 20 vagas precisa de entrada dimensionada para 20 ×
7,4 kW = 148 kW. Com DLM, pode-se dimensionar para a demanda real gerenciada. A economia
está no ramal de entrada, no transformador, no quadro e no cabeamento — não no software.

> **Consequência de arquitetura:** o valor do produto depende de o gerenciamento ser
> **confiável e auditável**. Um projetista elétrico assina uma ART assumindo que o
> gerenciador respeita o limite. Isso eleva o rigor exigido em fail-safe
> ([seção 10](#10-segurança-elétrica-e-comportamento-fail-safe)) e em registro histórico
> ([seção 12](#12-dados-e-persistência)) muito acima do de um software comum.

🟡 **Decisão pendente:** vale confirmar com um engenheiro eletricista responsável a
interpretação exata da norma (o texto completo é pago) e verificar as normas da
distribuidora local — várias já têm norma própria para recarga (ex.: NDU 042 da Energisa,
I-321.0043 da Celesc), que podem impor requisitos adicionais.

### 2.2 Referência funcional: cFos

O cFos Charging Manager é a referência de escopo. O que ele faz e importa para nós:
balanceamento dinâmico multi-carregador, mapeamento de fases, leitura de medidores de
múltiplos fabricantes, priorização entre usuários, excedente solar, e operação como
"proxy" OCPP entre carregador e uma nuvem de terceiros.

O que **não** vamos copiar: a amplitude de drivers do cFos (centenas de dispositivos) é
resultado de anos de acúmulo. Nossa vantagem tem que vir de profundidade no contexto
brasileiro, não de amplitude de catálogo.

---

## 3. Escopo

### 3.1 Dentro do escopo da v1 (MVP)

| # | Funcionalidade |
|---|---|
| F1 | Balanceamento dinâmico de carga entre múltiplos carregadores, por fase |
| F2 | Leitura do medidor do ponto de conexão via Modbus TCP/RTU |
| F3 | Controle de carregadores via OCPP 1.6J (papel de Central System) |
| F4 | Modelagem hierárquica da instalação (entrada → quadros → carregadores) |
| F5 | Suporte a redes brasileiras: mono 127/220 V, **bifásico 220 V**, trifásico 220/380 V |
| F6 | Comportamento fail-safe em perda de medidor, de rede ou de processo |
| F7 | UI web local para configuração, monitoramento e diagnóstico |
| F8 | Registro histórico auditável ("caixa-preta") de decisões e medições |
| F9 | Instalação e atualização offline via Docker Compose |

### 3.2 Fora do escopo da v1 (mas a arquitetura não pode inviabilizar)

- Nuvem, multi-site, gestão remota — **explicitamente adiado**, mas a fronteira de API
  deve ser desenhada de forma que a nuvem seja um consumidor futuro, não uma reescrita.
- Excedente solar / integração PV.
- Limitador de **demanda** em janela de 15 min (distinto do limite instantâneo de corrente —
  ver [seção 11.3](#113-demanda-contratada--grupo-a)). Alto valor no Brasil; forte candidato à v2.
- Faturamento, billing, gestão de usuários finais, RFID, roaming.
- EEBus, OCPP 2.0.1, Modbus para controle de carregador (só medidor na v1).
- Integração com Home Assistant / KNX.

### 3.3 Não-objetivos permanentes

⚠️ O software **não é dispositivo de segurança**. Não substitui disjuntor, DR, nem a
proteção interna do carregador. Isso é uma restrição de projeto, não uma ressalva de
documentação — ver [seção 10](#10-segurança-elétrica-e-comportamento-fail-safe).

---

## 4. Premissas e restrições

| Premissa | Impacto na arquitetura |
|---|---|
| Alvo: PC fanless, Ubuntu Server LTS, Docker | Sem restrição séria de CPU/RAM. Podemos usar runtime de alto nível. |
| Sem nuvem no MVP | Persistência local, sem dependência de rede externa em runtime. |
| Carregadores de terceiros via protocolo aberto | Camada de abstração de dispositivo é obrigatória desde o dia 1. |
| Mercado Brasil | Topologias elétricas específicas; normas ABNT e da distribuidora. |
| **Todo desenvolvimento e manutenção por IA, sem engenheiros no time** | **Restrição dominante.** Ver abaixo. |
| Prazo confortável (10+ meses) | Podemos investir em fundação e testes antes de funcionalidade. |

### 4.1 A restrição dominante: desenvolvimento sem engenheiros humanos

Esta é a premissa que mais molda o desenho, e merece ser explícita porque contraria
várias escolhas "óbvias" de arquitetura moderna:

- **Menos partes móveis vence performance.** Um monólito modular é depurável lendo um
  arquivo de log; um sistema distribuído exige correlacionar traces entre processos.
- **Linguagem legível vence linguagem rápida.** O gargalo do sistema é I/O de rede
  (Modbus, WebSocket), não CPU. Python é rápido o bastante e é a linguagem em que um
  agente de IA comete menos erros silenciosos.
- **Testes automatizados substituem o revisor humano.** Sem revisão de código, os
  invariantes precisam ser verificáveis por máquina. Ver [seção 15](#15-estratégia-de-testes-e-qualidade).
- **Toolchains complexas são risco existencial.** Cross-compilation C++, sistemas de
  build customizados e geração de código são exatamente onde um agente sem supervisão
  trava por dias. Evitar.
- ⚠️ **Nenhuma escolha de arquitetura remove a necessidade de validação elétrica humana.**
  Um eletricista/engenheiro precisa validar o comissionamento em campo. Isso não é
  substituível por software.

---

## 5. Decisões de arquitetura (ADRs)

### ADR-01 — Python 3.11+ com asyncio

**Decisão:** Python assíncrono como runtime principal.

**Alternativas:** C++ (EVerest), Go, Rust, Node/TypeScript.

**Justificativa:** As duas bibliotecas centrais do domínio são Python e assíncronas
(`ocpp`, `pymodbus`). O trabalho é I/O-bound. Python é a linguagem com maior densidade de
exemplos corretos para geração e manutenção por IA. Go seria a segunda escolha razoável
(binário único, deploy mais simples), mas perderia as bibliotecas de domínio maduras.

**Consequências:** Precisamos de disciplina com tipagem (`mypy --strict`) e com o loop de
eventos (nenhuma chamada bloqueante dentro do loop de controle).

### ADR-02 — Monólito modular, não microserviços

**Decisão:** Um único processo Python contendo os módulos de protocolo, motor de DLM,
persistência e API. Contêineres adicionais apenas para o que é genuinamente separado
(ex.: proxy reverso, se necessário).

> **Correção do desenho preliminar:** a primeira versão desta proposta mostrava OCPP,
> Modbus e o motor de DLM como contêineres separados. Isso está sendo revertido. O motor
> precisa de uma visão consistente e de baixa latência do estado de todos os dispositivos;
> separá-lo em processos introduziria um problema de estado distribuído — o problema mais
> difícil de depurar que existe — sem nenhum ganho compensatório.

**Consequências:** Um crash derruba tudo. Mitigado por `restart: always`, estado
persistido, e comportamento fail-safe definido nos carregadores ([seção 10](#10-segurança-elétrica-e-comportamento-fail-safe)).

### ADR-03 — Não adotar EVerest no MVP

**Decisão:** Não usar EVerest como fundação.

**Justificativa:** EVerest é um framework C++ modular para construir **firmware de estação
de carga** — o software que roda *dentro* do carregador, gerenciando o protocolo de controle
com o veículo (IEC 61851 / ISO 15118). Nós estamos do outro lado dessa fronteira:
comandamos carregadores prontos. Adotá-lo importaria a complexidade de um framework C++ com
barramento MQTT interno e sistema de módulos próprio, para usar uma fração pequena dele.

**Revisitar se:** a Inovum decidir fabricar o próprio hardware de EVSE. Aí o EVerest passa
a ser a escolha certa para o firmware — e nosso DLM continuaria sendo um componente separado
conversando com ele por OCPP.

### ADR-04 — Reuso de open-source: apenas licenças permissivas, sem copiar código

**Decisão:** Dependências devem ser MIT / BSD / Apache-2.0. Projetos concorrentes servem
como **referência de comportamento**, não como fonte de código.

Licenças verificadas (2026-08-11):

| Projeto | Licença | Uso pretendido |
|---|---|---|
| `ocpp` (Mobility House) | MIT | **Dependência direta.** Implementação de OCPP 1.6/2.0.1. |
| `pymodbus` | BSD 3-Clause | **Dependência direta.** Cliente/servidor Modbus TCP e RTU. |
| `evcc` | MIT (com ressalva) | Referência de arquitetura e de drivers. Ver abaixo. |
| `EVerest` | Apache-2.0 | Referência; não adotado no MVP (ADR-03). |

> **Correção:** eu havia afirmado que o evcc era LGPL-3.0 e que não deveria ser reutilizado
> em produto proprietário. **Está errado — o evcc é MIT**, portanto compatível com uso
> proprietário. A ressalva real é outra: o README declara que *"all sponsor-required
> components are excluded from the MIT License"*, exigindo token de patrocínio por instância.
> Ou seja, o núcleo é reutilizável, mas há componentes específicos fora da MIT. Isso muda a
> avaliação: o evcc passa a ser uma fonte legítima de estudo e de trechos do núcleo, desde
> que cada arquivo tenha seu cabeçalho de licença verificado individualmente.

🔴 **Bloqueante antes da Fase 2:** definir política escrita de reuso — quem verifica
cabeçalho de licença, e como registramos a proveniência de qualquer código derivado.
Sem engenheiros no time, isso precisa virar um passo automatizado no CI, não uma promessa.

### ADR-05 — SQLite para configuração, estado e histórico

**Decisão:** SQLite (modo WAL) como único banco. Sem PostgreSQL, sem banco de séries
temporais dedicado no MVP.

**Justificativa:** Instalação single-node, volume de dados modesto (dezenas de carregadores
× amostras de segundos), e zero administração — o que importa quando não há operador. Um
arquivo é trivial de fazer backup e de inspecionar.

**Revisitar se:** a retenção de histórico em alta resolução exceder o que o SQLite atende
confortavelmente, ou quando a nuvem entrar em cena.

### ADR-06 — OCPP em modo *local controller* com proxy transparente

**Decisão:** O sistema atua como Central System para os carregadores e, quando o cliente já
tem uma nuvem CPO, opera como **proxy**: encaminha as mensagens para a nuvem upstream e
intercepta/reconcilia apenas o que diz respeito a *smart charging*.

**Justificativa:** Um carregador OCPP fala com **um** Central System. Se o cliente já usa
uma plataforma de gestão, exigir que ele a abandone mata a venda. Esse modo é o que torna o
produto instalável em base existente. Também é o modo mais difícil de acertar.

🟡 **Decisão pendente:** o proxy é v1 ou v2? Recomendo **projetar** a fronteira na v1 e
**implementar** na v2, a menos que os primeiros clientes já tenham nuvem CPO.

---

## 6. Visão de componentes

```
┌──────────────────────────────────────────────────────────────────────┐
│  PC fanless — Ubuntu Server LTS                                      │
│                                                                       │
│  ┌────────────────── contêiner: inovum-dlm ────────────────────────┐ │
│  │                                                                  │ │
│  │   ┌────────────────── Camada de Protocolo ──────────────────┐   │ │
│  │   │  OCPP CSMS 1.6J      Modbus Master      (futuro: EEBus) │   │ │
│  │   │  (WebSocket server)  (TCP + RTU)                        │   │ │
│  │   └───────────┬──────────────────┬──────────────────────────┘   │ │
│  │               │                  │                               │ │
│  │   ┌───────────▼──────────────────▼───────────────────────────┐  │ │
│  │   │        Camada de Abstração de Dispositivo (DAL)          │  │ │
│  │   │  ChargePointDriver        MeterDriver                    │  │ │
│  │   │  — normaliza fabricantes para um modelo único —          │  │ │
│  │   └───────────────────────┬──────────────────────────────────┘  │ │
│  │                           │                                      │ │
│  │   ┌───────────────────────▼──────────────────────────────────┐  │ │
│  │   │                  NÚCLEO DE DLM                            │  │ │
│  │   │   Topologia · Alocador · Supervisor de Segurança          │  │ │
│  │   │   (puro, síncrono, determinístico, sem I/O)               │  │ │
│  │   └───────────────────────┬──────────────────────────────────┘  │ │
│  │                           │                                      │ │
│  │   ┌──────────┬────────────┴───────────┬──────────────────────┐  │ │
│  │   │ Config   │  Registrador histórico │   API HTTP + UI      │  │ │
│  │   │ (SQLite) │  ("caixa-preta")       │   (FastAPI)          │  │ │
│  │   └──────────┴────────────────────────┴──────────────────────┘  │ │
│  └──────────────────────────────────────────────────────────────────┘ │
│                                                                       │
│  ┌── contêiner: simuladores (só em dev/teste) ──────────────────────┐ │
│  │  Carregador OCPP simulado · Medidor Modbus simulado              │ │
│  └──────────────────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────────────┘
        │ Ethernet/Wi-Fi LAN              │ RS-485 / Ethernet
        ▼                                 ▼
   Carregadores (OCPP 1.6J)          Medidor do ponto de conexão
```

### 6.1 A fronteira mais importante: núcleo puro

O **Núcleo de DLM** não faz I/O. Ele recebe um *snapshot* imutável do estado do mundo e
devolve um conjunto de setpoints. Nada de rede, nada de banco, nada de relógio — o tempo
entra como parâmetro.

Essa é a decisão de desenho mais importante do documento, e a razão é a premissa 4.1:
um núcleo puro é **exaustivamente testável sem hardware**. Podemos rodar milhares de
cenários por segundo e verificar invariantes com testes baseados em propriedades. Toda a
lógica que decide corrente elétrica vive aqui; tudo que é difícil de testar (rede, tempo,
dispositivos) fica fora e é deliberadamente burro.

```python
# Assinatura conceitual — o coração do sistema
def compute_setpoints(
    topology: Topology,        # configuração da instalação (imutável)
    snapshot: WorldSnapshot,   # medições + estado dos carregadores + timestamp
    previous: AllocationState, # decisão anterior, para histerese e dwell time
) -> Allocation:               # setpoints por carregador + justificativa
    ...
```

O campo *justificativa* (`reason`) não é opcional: cada setpoint carrega o motivo pelo qual
foi escolhido ("limitado pela fase L2", "aguardando dwell time", "fallback por medidor
obsoleto"). É isso que torna o sistema diagnosticável em campo por alguém que não é o autor
do código.

---

## 7. Modelo de domínio

### 7.1 Topologia elétrica

A instalação é uma **árvore de nós com limites**, e a corrente aloca-se de folha para raiz:

```
GridConnectionPoint          limite por fase (disjuntor geral / demanda contratada)
 └── Panel                   sub-quadro, limite próprio por fase
      ├── Panel              aninhamento arbitrário
      └── ChargePoint        carregador
           └── Connector     ponto de recarga (uma tomada / um cabo)
```

Toda alocação precisa respeitar **simultaneamente** o limite de todos os nós ancestrais.
Um carregador na folha pode estar limitado pelo próprio disjuntor, pelo sub-quadro, ou pela
entrada — o motor precisa saber qual, e reportar.

### 7.2 Mapeamento de fases — o detalhe que os produtos europeus erram

Cada conector declara **de quais fases ele puxa corrente**:

| Tipo | Fases | Observação |
|---|---|---|
| Monofásico | L1 *ou* L2 *ou* L3 (+N) | A fase específica importa: dois carregadores mono na mesma fase somam. |
| **Bifásico** | duas fases, sem neutro | **Comum no Brasil, raro na Europa.** Puxa a mesma corrente em duas fases. |
| Trifásico | L1+L2+L3 | Corrente equilibrada nas três. |

Isso não é detalhe de configuração — é entrada do algoritmo. Se três carregadores
monofásicos estiverem todos na L1, o sistema tem 1/3 da capacidade que teria se estivessem
distribuídos, e o motor precisa modelar isso. Ferramentas desenhadas para o padrão europeu
(400 V trifásico com neutro) frequentemente assumem carga equilibrada e erram aqui.

🔴 **Bloqueante:** o mapeamento de fases precisa ser **verificado no comissionamento**,
não apenas digitado. Um mapeamento errado faz o sistema sobrecarregar uma fase acreditando
estar dentro do limite. Ver [seção 10.4](#104-comissionamento-como-requisito-de-segurança).

### 7.3 Estados do conector

```
Indisponível → Disponível → Ocupado(veículo conectado) → Carregando
                                     ▲                        │
                                     └──── Suspenso ◄─────────┘
                                     (por DLM ou pelo veículo)
```

Distinção que importa: **suspenso pelo DLM** (nós reduzimos a zero) é diferente de
**suspenso pelo veículo** (o carro parou de puxar, por bateria cheia ou agendamento
interno). Confundir os dois faz o alocador reservar corrente para um carro que não vai usá-la.
O OCPP expõe isso via `SuspendedEVSE` vs `SuspendedEV`.

---

## 8. Motor de DLM

### 8.1 Laço de controle

Período nominal de **1 s** para amostragem, com decisão de atuação sujeita a
amortecimentos (8.4).

```
1. AMOSTRAR    → lê medidor do ponto de conexão + corrente real de cada carregador
2. ESTIMAR     → calcula a carga da instalação que NÃO é de recarga:
                 carga_predial[f] = medidor[f] − Σ corrente_carregadores[f]
3. CALCULAR    → margem[f] = limite[f] − carga_predial[f] − reserva[f]
4. ALOCAR      → distribui a margem entre os carregadores ativos (8.2)
5. AMORTECER   → aplica banda morta, rampa e dwell time (8.4)
6. ATUAR       → envia setpoints alterados via OCPP/Modbus
7. REGISTRAR   → grava snapshot + decisão + justificativa
```

O passo 2 é o que torna o gerenciamento *dinâmico*: a corrente disponível para recarga é o
que sobra depois do consumo do resto da instalação, e esse resto varia o tempo todo.

⚠️ **Trabalhe sempre com corrente medida, não comandada.** Existe atraso entre comandar
uma corrente e o veículo efetivamente ajustar (a IEC 61851 admite alguns segundos, e alguns
veículos são bem mais lentos ou ignoram variações pequenas). Um laço que assume que o
comando virou realidade instantaneamente vai oscilar ou estourar o limite.

### 8.2 Algoritmo de alocação

Proposta: **water-filling com classes de prioridade**, resolvido iterativamente.

```
entrada: margem por fase, lista de carregadores ativos (com min/max e mapa de fases)

para cada classe de prioridade, da mais alta para a mais baixa:
    eleve igualmente a corrente de todos os carregadores não-saturados da classe
    até que um destes ocorra:
        · todos atingirem seu máximo             → sobra vai para a próxima classe
        · alguma fase atingir sua margem         → restrição vinculante, para
        · algum nó ancestral atingir seu limite  → restrição vinculante, para
    registre qual restrição travou (vira a "justificativa" do setpoint)
```

**Por que water-filling e não divisão proporcional simples:** com carregadores em fases
diferentes, o problema é acoplado — não existe uma divisão proporcional única que respeite
todas as fases. O water-filling converge para uma alocação *max-min justa*, que é a
propriedade intuitiva que o cliente espera ("ninguém é penalizado sem necessidade").

### 8.3 O caso difícil: corrente mínima e enfileiramento

⚠️ A IEC 61851 define **6 A como corrente mínima** de recarga. Não existe "carregar a 3 A" —
abaixo de 6 A é preciso **suspender**. Isso torna a alocação um problema com componente
discreto: com margem para 2,5 carregadores, um deles tem que parar.

Isso gera as decisões mais delicadas do sistema:

- **Quem para?** Política configurável: menor prioridade primeiro; empate resolvido por
  quem chegou por último (LIFO preserva sessões em andamento).
- **Rodízio.** Se três carros disputam vaga para dois, alternar em janelas de tempo é mais
  justo que congelar um deles. Mas rodízio agressivo é ruim — ver abaixo.
- ⚠️ **Retomada não é garantida.** Alguns veículos não retomam a recarga sozinhos após
  serem suspensos, exigindo intervenção do usuário. Isso é um comportamento conhecido e
  específico de modelo. **Portanto: prefira manter 6 A a suspender**, e trate suspensão
  como último recurso, com dwell time longo.

🟡 **Decisão pendente:** política padrão de enfileiramento. Recomendo começar
conservador — suspender o mínimo possível, dwell time de suspensão alto (ex.: 15 min), sem
rodízio automático na v1 — e só introduzir rodízio depois de dados de campo.

### 8.4 Estabilidade: evitando oscilação

Sem amortecimento, o laço oscila e desgasta contatores. Mecanismos, todos configuráveis:

| Mecanismo | Comportamento | Default proposto |
|---|---|---|
| Banda morta | Só atua se \|novo − atual\| ≥ limiar | 1 A |
| Rampa de subida | Aumento é gradual | 1 A/s |
| **Redução imediata** | Redução aplica sem rampa | ⚠️ sempre |
| Dwell time (setpoint) | Intervalo mínimo entre comandos ao mesmo carregador | 10 s |
| Dwell time (suspensão) | Intervalo mínimo antes de suspender/retomar | 5–15 min |
| Reserva de margem | Folga mantida abaixo do limite | 5 % ou 2 A |

⚠️ **A assimetria é intencional e é regra de segurança:** subir corrente é otimização e
pode esperar; **descer corrente é proteção e nunca pode ser adiada** por rampa, banda morta
ou dwell time. Qualquer refatoração que "simplifique" isso tratando os dois casos igualmente
introduz um risco físico. Isso deve estar coberto por teste explícito.

---

## 9. Camada de protocolos

### 9.1 OCPP 1.6J (papel de Central System)

Base instalada dominante no Brasil. JSON sobre WebSocket.

**Mensagens que importam para nós:**

| Direção | Mensagem | Uso |
|---|---|---|
| CP → CS | `BootNotification` | Identifica modelo/fabricante; dispara seleção de driver |
| CP → CS | `MeterValues` | Corrente/potência real por fase — **entrada do laço** |
| CP → CS | `StatusNotification` | Estado do conector (8.3) |
| CP → CS | `StartTransaction` / `StopTransaction` | Ciclo de sessão |
| CP → CS | `Heartbeat` | Detecção de perda de comunicação |
| CS → CP | `SetChargingProfile` | **Atuação** — impõe o limite de corrente |
| CS → CP | `ChangeConfiguration` | Ajusta intervalo de MeterValues, fallback |
| CS → CP | `TriggerMessage` | Força leitura sob demanda |
| CS → CP | `RemoteStopTransaction` | Último recurso, se o perfil não for respeitado |

**Armadilhas conhecidas — cada uma vira um teste de conformidade:**

1. 🔴 **Nem todo carregador implementa o perfil SmartCharging.** É opcional na OCPP 1.6.
   Sem ele, não há como limitar corrente por OCPP — só start/stop, o que é um controle
   grosseiro e ruim. **Isso precisa ser verificado por modelo antes de qualquer promessa
   comercial.**
2. Unidade do perfil: `A` vs `W`. Fabricantes divergem, e o número de fases assumido
   para converter entre eles também. Fonte clássica de erro por fator de 3.
3. `MeterValues` pode não incluir corrente por fase — alguns só reportam energia acumulada.
   Sem corrente por fase, o balanceamento por fase fica cego.
4. Perfis empilháveis (`stackLevel`) e propósitos (`ChargePointMaxProfile`,
   `TxDefaultProfile`, `TxProfile`) interagem de formas sutis. Usar o mínimo necessário.
5. Reconexão de WebSocket, IDs de transação sobreviventes a reboot, relógios dessincronizados.

### 9.2 Modbus (medidor)

Modbus TCP (Ethernet) e RTU (RS-485). O medidor do ponto de conexão é a entrada mais
crítica do sistema — se ele mente, o sistema sobrecarrega a instalação.

Cada modelo tem seu mapa de registradores. Solução: **perfis declarativos em arquivo**,
não código:

```yaml
# drivers/meters/exemplo_generico.yaml
name: Fabricante Modelo X
protocol: modbus_tcp
registers:
  current_l1: { address: 3000, type: float32, unit: A, scale: 1.0, word_order: big }
  current_l2: { address: 3002, type: float32, unit: A, scale: 1.0, word_order: big }
  current_l3: { address: 3004, type: float32, unit: A, scale: 1.0, word_order: big }
  voltage_l1: { address: 3010, type: float32, unit: V, scale: 1.0, word_order: big }
  power_total: { address: 3020, type: float32, unit: W, scale: 1.0, word_order: big }
validation:
  current_max_plausible: 1000   # rejeita leitura absurda
  staleness_timeout_s: 5        # ver seção 10
```

Adicionar um medidor novo vira escrever um YAML e um teste — tarefa que a IA executa com
segurança. Escrever código de driver por modelo, não.

⚠️ **Sinal do medidor:** é preciso saber se a corrente medida é importação, exportação ou
com sinal. Um erro de sinal com geração solar presente faz o sistema acreditar que há
margem quando não há. Deve haver verificação explícita no comissionamento.

🟡 **Decisão pendente:** definir os 2–3 modelos de medidor homologados primeiro. A escolha
deve considerar disponibilidade e suporte no Brasil.

---

## 10. Segurança elétrica e comportamento fail-safe

Esta seção é normativa para o projeto. Nenhuma otimização justifica violá-la.

### 10.1 Princípio: o software não é proteção

⚠️ A proteção da instalação é feita por disjuntor, DR e pela proteção do carregador,
dimensionados conforme NBR 5410 e NBR 17019 **de forma independente do software**. O DLM é
um otimizador que opera *dentro* de uma envoltória já protegida. Se o DLM falhar, a
instalação deve degradar para um estado seguro — nunca depender do DLM para não incendiar.

Consequência prática: **existe um limite estático de fallback**, configurado no
comissionamento, que a instalação suporta indefinidamente sem gerenciamento. Todo modo
degradado converge para ele.

### 10.2 Matriz de falhas

| Falha | Detecção | Resposta |
|---|---|---|
| Medidor não responde / leitura obsoleta | Timeout (default 5 s) | Degrada para limite estático de fallback |
| Leitura implausível | Validação de faixa | Descarta amostra; após N seguidas, trata como obsoleta |
| Carregador não responde | Heartbeat OCPP perdido | Assume que ele consome o **máximo** (pessimista) |
| Carregador ignora setpoint | Corrente medida > comandada + tolerância | Alarme; reduz os demais; último recurso `RemoteStop` |
| Processo DLM morre | Watchdog do contêiner | Reinicia; carregadores caem no fallback deles (10.3) |
| PC desliga | — | Carregadores caem no fallback deles (10.3) |
| Fase desequilibrada além do previsto | Comparação medidor × soma esperada | Alarme de mapeamento de fase incorreto |

⚠️ A linha "carregador não responde → assume consumo máximo" é contraintuitiva mas correta:
na dúvida sobre quanto um carregador está puxando, assumir o pior protege a instalação.

### 10.3 Fallback no próprio carregador — camada independente

🔴 **Requisito de comissionamento:** cada carregador deve ser configurado, no seu próprio
firmware, com uma **corrente de fallback segura** aplicada quando ele perde comunicação com
o Central System. Muitos carregadores OCPP suportam isso.

Essa é a única proteção que sobrevive ao PC desligar. Sem ela, um PC morto pode deixar todos
os carregadores em corrente máxima — exatamente o cenário que a NBR 17019 quer evitar quando
se dispensa o fator de demanda 1. **Se um modelo de carregador não suporta fallback, isso
precisa ser tratado como restrição de projeto elétrico**, não como detalhe de software.

### 10.4 Comissionamento como requisito de segurança

O software deve incluir um **assistente de comissionamento** que verifica, e não apenas
pergunta:

1. Comunicação com medidor e leitura plausível em repouso.
2. **Verificação de mapeamento de fase:** comanda um carregador por vez a uma corrente
   conhecida e confirma que a fase esperada foi a que subiu no medidor. Isso detecta
   fiação/configuração trocada — o erro mais perigoso e mais comum.
3. Verificação de sinal e de escala do medidor.
4. Confirmação de que cada carregador respeita `SetChargingProfile` (comanda um valor,
   mede o resultado).
5. Confirmação de que o fallback do carregador está configurado.
6. Registro assinado do comissionamento, para o dossiê da instalação.

Este assistente é entregável de **v1**, não de v2. É o que permite instalação por
eletricista sem conhecimento do software, e é a evidência auditável que sustenta a ART
do projetista.

---

## 11. Especificidades do mercado brasileiro

### 11.1 Topologias de rede

| Configuração | Onde | Impacto |
|---|---|---|
| Mono 127 V | SP, parte de RJ/MG | Baixa potência por ponto; limite de corrente aperta rápido |
| Mono 220 V | Sul, Nordeste, DF | — |
| **Bifásico 220 V** | Comum em residências | Duas fases, sem neutro. Modelagem específica (7.2) |
| Trifásico 220/380 V | Comercial, predial | Padrão para instalações com vários pontos |

Não existe "a rede brasileira". A configuração é entrada obrigatória de comissionamento, e
os cálculos de potência (`P = V × I × fases`) dependem dela. Assumir 230 V ou 400 V em
qualquer lugar do código é bug.

### 11.2 Normas

- **NBR 5410** — instalações elétricas de baixa tensão (base).
- **NBR 17019:2022** — alimentação de veículos elétricos (o gancho do produto, seção 2.1).
- **Normas da distribuidora** — várias já publicaram norma específica para recarga
  (ex.: NDU 042 / Energisa, I-321.0043 / Celesc). Variam por concessionária e podem impor
  requisitos de medição e de potência.

🟡 O produto deve permitir configurar limites vindos da norma da distribuidora local como
um nó de restrição adicional na topologia.

### 11.3 Demanda contratada — Grupo A

Consumidores do Grupo A (média tensão — prédios comerciais, condomínios grandes, frotas)
pagam por **demanda contratada** medida em janelas de 15 minutos, com multa significativa
ao ultrapassar. Também há **horário de ponta**, com tarifa muito superior.

Isso muda a natureza do problema: além de limitar **corrente instantânea** (proteção
elétrica), há valor enorme em limitar a **média de 15 minutos** (proteção financeira). São
algoritmos diferentes — o segundo pode permitir picos curtos desde que a média feche.

Está **fora do escopo da v1**, mas é provavelmente o maior diferencial comercial no Brasil
e o candidato natural à v2. A arquitetura deve acomodá-lo: o alocador já recebe limites por
nó, então um "limite dinâmico derivado da janela de demanda" entra como mais uma restrição,
sem reescrita.

---

## 12. Dados e persistência

Três categorias, com políticas distintas:

| Categoria | Conteúdo | Retenção |
|---|---|---|
| **Configuração** | Topologia, drivers, limites, políticas | Permanente, versionada, exportável |
| **Estado operacional** | Sessões, estado de conectores, alocação atual | Sobrevive a restart |
| **Histórico ("caixa-preta")** | Snapshot + decisão + justificativa, 1 Hz | Alta resolução ~30 dias; agregados por mais tempo |

O histórico não é telemetria de conveniência — é **evidência**. Quando um cliente alegar que
o sistema estourou o limite, ou quando um disjuntor abrir, a única forma de responder sem
engenheiros disponíveis é ter o registro completo de o que foi medido, o que foi decidido e
por quê.

Requisitos:
- Configuração exportável/importável em arquivo legível (permite reprodução de um caso de
  campo em laboratório — essencial para depuração remota).
- Migrações de esquema automáticas e reversíveis.
- Backup: um único arquivo SQLite copiável.

---

## 13. API e UI

**API HTTP (FastAPI)**, com OpenAPI gerado. Serve a UI local e é a fronteira por onde a
nuvem futura vai entrar — por isso deve ser desenhada como API de produto desde já, mesmo
que o único consumidor da v1 seja a própria UI.

**UI local** — três públicos, três telas:

1. **Instalador/eletricista** — assistente de comissionamento (10.4). Público que não conhece
   o software. Prioridade máxima de clareza.
2. **Síndico/gestor** — visão de estado atual, histórico de consumo, alarmes.
3. **Suporte técnico** — diagnóstico profundo: estado bruto de dispositivos, log de decisões
   com justificativa, exportação de caso.

🟡 **Decisão pendente (stack de front-end):** recomendo **evitar SPA com build pesado**.
Server-side rendering com HTMX, ou uma SPA mínima sem toolchain complexa, reduz muito a
superfície de manutenção — coerente com a premissa 4.1. Um projeto React com build quebrado
e sem quem conserte é um risco real.

---

## 14. Empacotamento, deploy e atualização

- **Docker Compose** com imagens fixadas por *digest* (não por tag móvel — reprodutibilidade).
- **Instalação offline obrigatória:** sites de cliente podem não ter internet confiável.
  Entregar um bundle (`docker save`) + script de instalação que não requer registry.
- **Atualização com rollback:** versão anterior mantida; falha de health check volta atrás
  automaticamente. Sem engenheiro em campo, uma atualização ruim que não reverte sozinha
  é uma visita técnica.
- **Migração de configuração** validada em teste antes de aplicar.
- **Modo somente-leitura de emergência:** desligar o gerenciamento e cair no limite estático
  de fallback deve ser uma ação de um clique, disponível mesmo com a UI degradada.

🟡 O sistema operacional (Ubuntu) e sua atualização também precisam de política. Recomendo
Ubuntu Server LTS com `unattended-upgrades` restrito a segurança, e nunca atualização
automática de Docker ou kernel sem janela.

---

## 15. Estratégia de testes e qualidade

**Esta seção é a compensação direta da premissa 4.1.** Sem revisor humano, a suíte de testes
é o único mecanismo que impede uma regressão de virar um disjuntor aberto — ou pior.

### 15.1 Testes baseados em propriedades sobre o núcleo

Como o núcleo é puro (6.1), podemos verificar invariantes contra entradas geradas
automaticamente (`hypothesis`). Invariantes obrigatórios:

```
Para QUALQUER topologia válida e QUALQUER snapshot:
  I1. Σ corrente alocada por fase ≤ limite da fase, em todo nó da árvore
  I2. Cada setpoint é 0 OU está em [6 A, máximo do carregador]  ← nunca entre 0 e 6
  I3. Nenhum setpoint excede o máximo do carregador nem o do conector
  I4. Prioridade é monotônica: classe maior nunca recebe menos que classe menor
      em disputa pelo mesmo recurso
  I5. Determinismo: mesma entrada ⇒ mesma saída
  I6. Reduções nunca são adiadas por rampa/banda morta/dwell time
  I7. Com medidor obsoleto, a alocação nunca excede o limite estático de fallback
```

I2, I6 e I7 são invariantes de segurança. Devem ter testes dedicados e nomeados como tal,
para que fique evidente a qualquer futura alteração que quebrá-los é inaceitável.

### 15.2 Simuladores — entregáveis de Fase 1

- **Carregador OCPP simulado**: usa a mesma lib `ocpp` no papel de ChargePoint. Precisa
  simular também *mau comportamento*: ignorar perfis, reportar MeterValues sem corrente por
  fase, desconectar, responder devagar, usar `W` em vez de `A`.
- **Medidor Modbus simulado**: `pymodbus` em modo servidor, alimentado por perfis de carga
  predial realistas (incluindo o pico noturno que coincide com a recarga).

Sem esses simuladores, todo desenvolvimento depende de hardware físico — e o
desenvolvimento por IA fica bloqueado a cada iteração. **Eles destravam a velocidade de
todo o resto do projeto.**

### 15.3 Testes de cenário

Cenários declarativos em YAML, executados de ponta a ponta contra os simuladores:

```yaml
scenario: pico predial durante recarga de tres veiculos
grid: { phases: 3, voltage: 220, limit_a: 63 }
chargers:
  - { id: cp1, phases: [L1], max_a: 32 }
  - { id: cp2, phases: [L1, L2], max_a: 32 }   # bifásico
  - { id: cp3, phases: [L1, L2, L3], max_a: 32 }
building_load:
  - { at: 0s,   l1: 10, l2: 10, l3: 10 }
  - { at: 300s, l1: 45, l2: 20, l3: 15 }        # pico na L1
expect:
  - never: phase_current_exceeds_limit
  - never: setpoint_between_zero_and_six
  - at_end: all_chargers_within_limits
```

### 15.4 Testes de conformidade por modelo de dispositivo

Para cada carregador e medidor homologado, uma suíte que roda contra o hardware real e
registra o comportamento observado (suporta SmartCharging? unidade `A` ou `W`? reporta
corrente por fase? tem fallback?). O resultado vira a **matriz de compatibilidade** —
documento comercial e técnico ao mesmo tempo.

### 15.5 Portões automatizados de CI

Como não há revisão humana, o CI é o portão. Mínimo:

- `mypy --strict` sem erros
- cobertura do núcleo de DLM ≥ 95 % (o resto do sistema, menos)
- testes de propriedade sobre invariantes de segurança — falha bloqueia merge
- verificação automática de licença de todas as dependências (ADR-04)
- todos os cenários de 15.3 passando

---

## 16. Segurança da informação

Mesmo local, o sistema é alcançável na LAN do cliente.

- **Endpoint OCPP:** OCPP 1.6 Security Profile 1 (Basic Auth) no mínimo; TLS (Profile 2)
  quando o carregador suportar. Cada carregador com credencial própria.
- **UI/API:** autenticação obrigatória, sem credencial padrão fixa — gerar senha única na
  instalação e forçar troca.
- **Sem exposição à internet por padrão.** Se um cliente quiser acesso remoto, a orientação
  é VPN, não redirecionamento de porta.
- **Modbus não tem autenticação** por natureza; a mitigação é segmentação de rede (VLAN
  dedicada para os dispositivos de energia).
- Atualizações de dependência com verificação de vulnerabilidades no CI.

🟡 O ponto mais frágil aqui é operacional, não técnico: instalações reais tendem a ficar
em redes planas com senha compartilhada. Vale definir uma recomendação de rede padrão que
o instalador siga.

---

## 17. Roadmap

Prazo total confortável (10+ meses) permite investir pesado em fundação antes de
funcionalidade — o que é a escolha certa dado o modelo de desenvolvimento.

| Fase | Duração | Entregável | Critério de saída |
|---|---|---|---|
| **0 — Fundação** | 3–4 sem | Repositório, CI, esqueleto, modelo de domínio, **compra do hardware de teste** | CI verde; topologia modelável em teste |
| **1 — Simuladores e protocolo** | 8–10 sem | Simuladores de carregador e medidor; OCPP CSMS lendo MeterValues; Modbus lendo medidor real | Um carregador real e um medidor real visíveis na UI, sem controle |
| **2 — Núcleo de DLM** | 10–12 sem | Alocador com water-filling, invariantes I1–I7, amortecimento | Todos os cenários de 15.3 passando; controle real de 2+ carregadores |
| **3 — Comissionamento e UI** | 8 sem | Assistente de comissionamento (10.4), UI de operação e diagnóstico | Instalação executável por eletricista sem apoio |
| **4 — Robustez** | 8–10 sem | Matriz de falhas (10.2) completa, caixa-preta, atualização com rollback | Injeção de falhas sem violar invariantes de segurança |
| **5 — Piloto de campo** | contínuo | 1–2 sites reais da Inovum | 30 dias sem violação de limite; dados para calibrar defaults |

🔴 **Caminho crítico é o hardware, não o software.** A compra dos carregadores e do medidor
de homologação precisa acontecer na Fase 0. Se chegar na Fase 2, atrasa tudo — e a Fase 1
existe justamente para que a ausência de hardware não bloqueie o desenvolvimento.

---

## 18. Riscos

| # | Risco | Prob. | Impacto | Mitigação |
|---|---|---|---|---|
| R1 | ⚠️ Falha de controle causa sobrecarga real | Baixa | **Crítico** | Fallback do carregador (10.3); limite estático; invariantes testados; software nunca é a única proteção |
| R2 | Carregadores-alvo não suportam SmartCharging | **Média** | **Alto** | Verificar por modelo na Fase 0/1, antes de compromisso comercial |
| R3 | Mapeamento de fase incorreto em campo | Média | **Alto** | Verificação ativa no comissionamento (10.4), não configuração manual |
| R4 | Manutenção por IA acumula dívida até travar | Média | Alto | Monólito simples; cobertura alta; documentar decisões (este doc); recusar complexidade |
| R5 | Veículos não retomam após suspensão | **Alta** | Médio | Evitar suspensão; dwell time longo; documentar por modelo |
| R6 | Hardware de teste atrasa | Média | Alto | Simuladores na Fase 1; compra na Fase 0 |
| R7 | Ausência de validação elétrica humana | — | **Crítico** | 🔴 Contratar engenheiro eletricista responsável — ver seção 19 |
| R8 | Reuso indevido de código licenciado | Baixa | Alto | Verificação de licença no CI (ADR-04) |

---

## 19. Questões em aberto

### 19.1 🔴 Bloqueantes — precisam de decisão antes da Fase 1

1. **Engenheiro eletricista responsável.** O modelo "desenvolvimento 100 % por IA" funciona
   para o software. **Não funciona para a validação elétrica.** Alguém habilitado precisa
   validar a topologia, os limites de fallback e o comissionamento de cada instalação, e
   assumir responsabilidade técnica. Quem é essa pessoa? Sem resposta, o produto não deveria
   comandar corrente em instalação real.
2. **Modelos de carregador a homologar primeiro.** Precisamos da lista para verificar
   suporte a SmartCharging (R2). Qual é a base instalada real da Inovum?
3. **Modelo de medidor.** Qual medidor a Inovum já usa ou pretende especificar?
4. **Perfil de cliente da v1:** residencial/condomínio (Grupo B) ou comercial/frota
   (Grupo A)? Isso decide se o limitador de demanda de 15 min (11.3) sobe de prioridade.

### 19.2 🟡 Decisões com default proposto

5. **Proxy OCPP (ADR-06):** v1 ou v2? Default proposto: projetar na v1, implementar na v2 —
   a menos que os primeiros clientes já tenham nuvem CPO.
6. **Política de enfileiramento (8.3):** default conservador, sem rodízio automático.
7. **Stack de front-end (13):** default sem build pesado.
8. **Escala típica:** quantos carregadores por site? 5, 20, 100? Muda pouco a arquitetura
   até ~100, mas define os cenários de teste.

### 19.3 Perguntas de negócio que afetam a arquitetura

9. **Modelo comercial:** vendido junto com o carregador, licença perpétua, ou assinatura?
   Assinatura exige checagem de licenciamento e, portanto, alguma conectividade — o que
   contradiz "100 % local". Precisa ser resolvido antes de fechar a fronteira de rede.
10. **Quem instala e dá suporte?** Se for rede de parceiros, o assistente de comissionamento
    e a matriz de compatibilidade sobem muito de prioridade.
11. **A Inovum pretende fabricar hardware de EVSE?** Se sim, o ADR-03 (EVerest) deve ser
    revisitado em 12–18 meses.

---

## Apêndice A — Glossário

| Termo | Significado |
|---|---|
| **DLM** | *Dynamic Load Management* — gerenciamento dinâmico de carga |
| **EVSE** | *Electric Vehicle Supply Equipment* — o carregador |
| **OCPP** | *Open Charge Point Protocol* — protocolo carregador ↔ sistema de gestão |
| **CSMS / Central System** | O sistema de gestão, papel que nosso software assume |
| **Water-filling** | Algoritmo de alocação que eleva todos igualmente até saturar restrições |
| **Dwell time** | Tempo mínimo entre mudanças, para evitar oscilação |
| **Fator de demanda** | Razão entre demanda máxima e potência instalada (NBR 17019: = 1 sem controle) |
| **Grupo A / Grupo B** | Classes tarifárias ANEEL — média tensão com demanda contratada / baixa tensão |
| **ART** | Anotação de Responsabilidade Técnica |

## Apêndice B — Referências

- ABNT NBR 17019:2022 — Instalações elétricas de baixa tensão: alimentação de veículos elétricos
- ABNT NBR 5410 — Instalações elétricas de baixa tensão
- IEC 61851 — Sistema de recarga condutiva para veículos elétricos
- OCPP 1.6 / 2.0.1 — Open Charge Alliance
- Energisa NDU 042; Celesc I-321.0043 — normas de distribuidora para recarga
- `mobilityhouse/ocpp` (MIT); `pymodbus-dev/pymodbus` (BSD-3); `evcc-io/evcc` (MIT, com
  componentes sponsor-gated); `EVerest/EVerest` (Apache-2.0)
