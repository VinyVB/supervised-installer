# Arquitetura — Sistema de DLM Inovum

**Status:** Rascunho para revisão · **Versão:** 0.4 · **Data:** 2026-08-11

> 🟢 **O núcleo descrito nas seções 6 a 8 está implementado** em
> [`inovum-dlm/`](../inovum-dlm/README.md): modelo de domínio, cálculo de margem com
> hierarquia de medição, alocador water-filling com prioridades e fila, amortecimento
> assimétrico, e os invariantes I1–I8 verificados por teste de propriedade. O condomínio de
> referência (7.5) roda como cenário canônico em CI.

> **v0.1 → v0.2:** responsável técnico definido (R7 resolvido); hardware-alvo especificado
> (Teison Smart Mini, ABB Terra AC, Autel; medidor Chint DTSU666); escopo solar removido;
> topologia generalizada para **hierarquia de medição**
> ([7.4](#74-hierarquia-de-medição--generalização-obrigatória-na-v1)).
>
> **v0.3 → v0.4:** plano de medição definido pela Inovum — **67 medidores** (entrada,
> torres e uma por unidade), com o andar **derivado pela soma dos apartamentos**, e um
> gateway Modbus TCP/IP por andar. Isso resolve R13 e R14 e cria R13b (derivação
> incompleta). Núcleo de decisão implementado e testado.
>
> **v0.2 → v0.3:** incorporado o **caso de referência do condomínio de 2 torres**
> ([7.5](#75-caso-de-referência-condomínio-2-torres--8-andares--4-apartamentos)), que
> confirma o modelo de grupos/subgrupos e expõe dois problemas de dimensionamento no plano
> atual: 🔴 **um medidor só na entrada não protege os disjuntores de andar e torre** (7.5.3)
> e 🔴 **19 medidores não cabem em um único barramento RS-485** (9.2.5). Política de fila
> revista para exigir rodízio na v1 (8.3).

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

O cFos Charging Manager não é referência teórica: **é a ferramenta que a Inovum usa em
produção hoje**, com os mesmos carregadores e o mesmo medidor que o produto novo vai
suportar. Isso é um ativo raro no início de um projeto — significa que existe um sistema de
referência funcionando, contra o qual podemos comparar comportamento em bancada, e uma
operação real cujas dores já são conhecidas.

🔴 Aproveitar isso é uma ação concreta: **catalogar o que hoje incomoda no cFos** (limitações,
falhas recorrentes, o que o cliente pede e ele não faz). Essa lista é o melhor insumo de
requisitos que o projeto pode ter, e só a Inovum a possui.

O que ele faz e importa para nós:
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
| F10 | **Modelo de dados com hierarquia de medição** (múltiplos medidores em níveis distintos) — ver 7.4 |

### 3.2 Fora do escopo da v1 (mas a arquitetura não pode inviabilizar)

- Nuvem, multi-site, gestão remota — **explicitamente adiado**, mas a fronteira de API
  deve ser desenhada de forma que a nuvem seja um consumidor futuro, não uma reescrita.
- **Excedente solar / integração PV — descartado pela Inovum.** O produto faz controle de
  DLM da rede: mede o tronco de entrada e distribui aos carregadores o excedente disponível.
- **Medição por apartamento em operação** (cenário de instalação individual). O *modelo de
  dados* entra na v1 (F10); a operação com múltiplos medidores físicos entra na v2.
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

### 7.4 Hierarquia de medição — generalização obrigatória na v1

A Inovum definiu dois cenários de instalação:

**Cenário A — medição central (v1 operacional).** Um medidor no tronco de entrada. Os
carregadores dividem o excedente da entrada. É o que o cFos faz hoje na operação atual.

```
Tronco de entrada  ── medidor central (DTSU666)  · limite: disjuntor geral
 ├── cp1
 ├── cp2
 └── cp3
```

**Cenário B — medição individual por apartamento (v2 operacional).** O carregador fica
**depois do medidor do apartamento**, de modo que o morador paga a própria recarga. Aqui
existem **duas restrições dinâmicas aninhadas**:

```
Tronco de entrada  ── medidor central          · limite do prédio
 ├── Apto 101      ── medidor do apto 101      · limite do disjuntor do apto
 │    └── cp101
 ├── Apto 102      ── medidor do apto 102      · limite do disjuntor do apto
 │    └── cp102
 └── ...
```

O carregador do apto 101 disputa corrente **com a carga do próprio apartamento** (chuveiro,
ar-condicionado, forno) *e* está sujeito ao limite do prédio. As duas restrições são
dinâmicas e independentes.

#### Por que isso entra na v1 mesmo sem ser operacional

O Cenário A é **caso particular** do Cenário B — uma árvore com um único nó medido. Se
modelarmos só o caso plano agora, o alocador vai assumir "existe um medidor" em vez de
"cada nó pode ter um medidor", e o Cenário B viraria reescrita do núcleo. Generalizar agora
custa quase nada; retrofitar depois custa o coração do sistema.

A regra fica:

```python
def headroom(node, snapshot):
    if node.meter is not None:
        # nó medido: o que sobra é o limite menos a carga NÃO-recarga medida neste nó
        outra_carga = snapshot.meter[node.meter] - soma_corrente_carregadores_abaixo(node)
        return node.limit - outra_carga - node.reserve
    else:
        # nó não medido: só o limite estrutural (disjuntor/cabo) restringe
        return node.limit
```

O alocador então respeita o **mínimo entre todos os `headroom` da raiz até a folha** — o que
já é o comportamento descrito em 7.1, agora com origem dinâmica em cada nível.

⚠️ **O Cenário B tem um limite físico que o software não resolve — ver [8.5](#85-cargas-em-degrau-o-caso-do-chuveiro-elétrico).**

### 7.5 Caso de referência: condomínio 2 torres × 8 andares × 4 apartamentos

Contrato em negociação pela Inovum, adotado aqui como **cenário de teste canônico** — se a
arquitetura atende este caso, atende a maioria.

#### 7.5.1 Topologia

```
Entrada  ── medidor central                      · disjuntor geral: A DEFINIR
 ├── Torre A            (busway)                 · 400 A
 │    ├── Andar 1                                · 125 A
 │    │    ├── Apto 101 · 50 A ── cp101          (carregador APÓS o disjuntor da unidade)
 │    │    ├── Apto 102 · 50 A ── cp102
 │    │    ├── Apto 103 · 50 A ── cp103
 │    │    └── Apto 104 · 50 A ── cp104
 │    ├── Andar 2 … Andar 8                      · 125 A cada
 └── Torre B            (idem)                   · 400 A
```

**Sim, é exatamente o modelo de grupos e subgrupos do cFos**, e o aninhamento arbitrário da
seção 7.1 já o expressa sem nenhuma extensão: `Panel` contém `Panel` contém `ChargePoint`.
Total: 64 apartamentos, 64 carregadores, 4 níveis de restrição.

#### 7.5.2 A conta de sobrescrição — o que o DLM está realmente fazendo

| Nível | Qtd | Disjuntor | Soma dos filhos | Sobrescrição |
|---|---|---|---|---|
| Torre | 2 | 400 A | 8 × 125 A = 1 000 A | **2,5 ×** |
| Andar | 16 | 125 A | 4 × 50 A = 200 A | **1,6 ×** |
| Apartamento | 64 | 50 A | — | — |

Somando na base: 64 × 50 A = **3 200 A de disjuntores de unidade sobre 800 A de torres —
4 × de sobrescrição**. Se todos os 64 carregadores puxassem 32 A ao mesmo tempo, seriam
2 048 A contra 800 A disponíveis. O DLM não é otimização aqui: é o que torna a instalação
possível. É exatamente o caso que a NBR 17019 endereça (seção 2.1).

#### 7.5.3 🔴 O problema do plano de medição: um medidor na entrada não protege os níveis intermediários

O plano descrito prevê **um medidor na entrada** e grupos/subgrupos para torre, andar e
apartamento. Aqui está a falha, e ela é séria:

Agrupar carregadores por andar permite somar **a corrente dos carregadores** daquele andar
(via `MeterValues` do OCPP). Isso protege o disjuntor do andar contra a carga **de recarga**.
Mas o disjuntor de 125 A do andar carrega **a carga dos 4 apartamentos também** — chuveiro,
ar-condicionado, forno — e essa parcela é **invisível** para um medidor que está na entrada.

Cenário real, 19 h de um dia útil:

| | Corrente no andar |
|---|---|
| 2 dos 4 apartamentos com chuveiro ligado (34 A cada) | 68 A |
| Demais cargas dos 4 apartamentos | ~20 A |
| **Subtotal não medido pelo sistema** | **88 A de 125 A** |
| Margem real para recarga | **37 A** |
| Alocação do DLM enxergando só a entrada (que tem folga) | 4 × 32 A = **128 A** |
| **Total no disjuntor do andar** | **216 A → 173 % de 125 A** |

⚠️ **Resultado: o disjuntor do andar abre, e 4 apartamentos ficam sem energia.** Não é
hipótese remota — 19 h em condomínio brasileiro é exatamente o horário em que chuveiro e
carro plugado coincidem. Aconteceria com frequência, e o culpado aparente seria o sistema
de recarga recém-instalado.

O mesmo raciocínio vale, em escala maior, para o disjuntor de 400 A da torre: uma abertura
ali derruba **32 apartamentos**.

#### 7.5.4 ✅ Plano de medição definido: 67 medidores, andar derivado por soma

A regra é direta: **um nível só pode ser gerenciado dinamicamente se tiver medição válida.**
Sem medição, o nó só admite limite estático — e limite estático significa reservar
conservadoramente, que é justamente o desperdício que o produto existe para eliminar.

**Plano adotado pela Inovum:**

| Nível | Medidores | Como a carga do nível é conhecida |
|---|---|---|
| Entrada | 1 | Medição direta |
| Torre | 2 | Medição direta |
| Andar | **0** | **Derivada:** soma dos 4 medidores de apartamento |
| Apartamento | 64 | Medição direta |
| **Total** | **67** | |

Este plano é melhor que a proposta anterior de 19 medidores, e o motivo é a posição do
carregador: como ele fica **depois do medidor da unidade**, o medidor do apartamento vê a
carga do morador *somada* à do carro. A soma dos 4 apartamentos é, portanto, exatamente a
carga do andar — o disjuntor de 125 A fica protegido dinamicamente **sem medidor próprio**.
E, de quebra, resolve o nível do apartamento, que na proposta anterior ficaria estático.

⚠️ **A derivação tem uma fragilidade que exige regra explícita no software.** Se um medidor
de apartamento ficar obsoleto, a soma do andar sai **subestimada** — e o erro aponta na
direção perigosa, com margem aparente maior que a real. Por isso:

> **Regra de obsolescência para nós derivados:** se *qualquer* parcela estiver ausente ou
> obsoleta, a derivação inteira é inválida e o andar degrada para o limite estático. Uma
> derivação incompleta nunca é tratada como parcial.

Implementado em `headroom.py` e coberto por
`test_stale_apartment_meter_invalidates_the_derived_floor`.

#### 7.5.4.1 Gateways: um por andar

A Inovum definiu **um gateway Modbus TCP/IP por andar** — 16 gateways, 4 medidores por
barramento RS-485. Isso resolve o orçamento de varredura de 9.2.5 com folga: ~0,3 s por
andar, e os 16 andares varrem **em paralelo** sobre a rede Ethernet. Também respeita o
limite elétrico de cargas por segmento sem esforço.

Restam os medidores de entrada e de torre, que precisam de destino: 🟡 gateway próprio ou
agregados a um dos gateways de andar. Recomendo **gateway próprio para entrada + torres** —
são os três medidores mais críticos da instalação e merecem um caminho que não dependa da
infraestrutura de um andar específico.

#### 7.5.5 Redistribuição entre níveis — o comportamento descrito está correto

> *"Se um andar tiver sua potência reduzida, esse novo excedente é redistribuído para os
> demais veículos."*

Correto, com uma precisão importante sobre **onde** o excedente reaparece. Quando a carga
dos apartamentos do andar 3 sobe, os carregadores do andar 3 cedem corrente. Essa corrente
**não** é redistribuída dentro do andar 3 (o gargalo é lá) — ela volta a ficar disponível
**no nó pai, a torre**, e é o water-filling (8.2) que a reoferece aos andares 1, 2 e 4–8,
respeitando o disjuntor de 125 A de cada um.

É exatamente por isso que a alocação é resolvida por water-filling sobre a árvore inteira, e
não por divisão de cotas fixas por grupo: a redistribuição entre irmãos cai como consequência
natural do algoritmo, sem regra especial.

#### 7.5.6 ⚠️ Escala muda a política de fila

Com 4 × de sobrescrição e 64 unidades, **a fila (8.3) deixa de ser caso de borda e vira
regime normal de operação** em horário de pico. Isso invalida a recomendação anterior de
"sem rodízio automático na v1": com 64 moradores pagantes, deixar 20 permanentemente parados
enquanto 12 carregam não é aceitável comercialmente nem defensável em assembleia de
condomínio.

**Rodízio justo com janela de tempo sobe para requisito de v1** neste perfil de cliente, com
o cuidado de 8.3 (veículos que não retomam) resolvido por janelas longas — dezenas de
minutos, não segundos.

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

**Política revista após o caso de referência (7.5.6):** a recomendação inicial era começar
sem rodízio automático na v1. **Isso não se sustenta em condomínio com alta sobrescrição.**
Com 64 unidades disputando 4 × mais capacidade do que existe, a fila é regime normal em
horário de pico, e um rodízio ausente significa moradores permanentemente parados — problema
comercial e de assembleia, não técnico.

Política para a v1:
- Suspender o mínimo possível; preferir sempre 6 A a parar (risco de não retomada).
- Dwell time de suspensão longo: **dezenas de minutos**, nunca segundos.
- **Rodízio justo por janela de tempo**, com contabilização de energia já entregue na
  sessão, para que quem esperou tenha prioridade na janela seguinte.
- Prioridade configurável por unidade, para casos legítimos (acessibilidade, uso comercial).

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

### 8.5 Cargas em degrau: o caso do chuveiro elétrico

No Cenário B (7.4), o carregador divide o disjuntor do apartamento com cargas residenciais
brasileiras que ligam **em degrau**, sem aviso. O caso extremo é o chuveiro elétrico:
7 500 W em 220 V são **34 A instantâneos**.

Exemplo concreto — apartamento com disjuntor de 50 A:

| Momento | Carga base | Carregador | Total | vs. disjuntor |
|---|---|---|---|---|
| Regime | 8 A | 32 A | 40 A | 80 % — ok |
| Chuveiro liga | 42 A | 32 A | **74 A** | **148 %** |

**O DLM consegue evitar esse disparo?** Depende inteiramente do **tempo total de reação**, e
a resposta é "provavelmente sim, mas precisa ser medido, não assumido".

Um disjuntor curva C conforme IEC 60898 tem duas regiões. Na região **magnética** (5–10 × In)
o disparo é instantâneo — nenhum DLM ajuda, e nem deveria: isso é curto-circuito. Na região
**térmica**, que é onde 148 % de In cai, o disparo leva de dezenas de segundos a minutos.
Ou seja, há janela — desde que a cadeia inteira feche dentro dela:

```
poll Modbus (≤1 s) → decisão (ms) → SetChargingProfile via OCPP (~0,1–1 s)
   → carregador ajusta PWM → ⚠️ VEÍCULO responde (IEC 61851 admite até 5 s; alguns bem mais)
```

⚠️ **O elo mais lento não é nosso.** O tempo de resposta do veículo varia por modelo e não
está sob nosso controle. Por isso:

1. 🔴 **O tempo de reação ponta a ponta deve ser medido por modelo de carregador** e
   registrado na matriz de compatibilidade (15.4). É um número de segurança, não uma métrica
   de desempenho.
2. **A reserva no Cenário B deve ser dimensionada pelo maior degrau esperado**, não por
   percentual. Se o apartamento tem chuveiro de 34 A, a reserva precisa considerar esse
   degrau — o que na prática significa limitar o carregador bem abaixo do máximo em
   instalações com chuveiro no mesmo disjuntor.
3. **Isso é uma decisão de projeto elétrico, não de software.** Se a conta não fecha, a
   resposta correta é circuito dedicado ou disjuntor maior — não confiar no DLM para
   segurar. Cabe ao responsável técnico decidir isso no projeto de cada instalação.

O produto deve **calcular e exibir essa margem no comissionamento**, pedindo ao instalador o
maior degrau de carga previsto no circuito, e alertando quando a configuração depender de
uma reação mais rápida do que a medida para aquele carregador.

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

#### 9.1.1 Modelos homologados na v1

A Inovum definiu três modelos, todos com Ethernet, RFID e OCPP aberto:

| Modelo | Situação | Observações |
|---|---|---|
| **Teison Smart Mini** | Vendido pela Inovum | Prioridade máxima de homologação — é o hardware que controlamos comercialmente |
| **ABB Terra AC** | Recomendado | OCPP 1.6J a partir do FW 1.8.32 |
| **Autel MaxiCharger AC** | Recomendado | OCPP 1.6J (linha Ultra também 2.0.1) |

> 🟢 **R2 cai de risco alto para médio.** A Inovum já opera hoje esses três modelos com o
> cFos fazendo gerenciamento de carga. Isso é evidência de campo de que os três respondem a
> `SetChargingProfile` na configuração real de uso — o risco deixa de ser "será que dá?" e
> passa a ser "quais são as peculiaridades de cada um?".

**Peculiaridades a verificar na Fase 1** (cada uma vira caso de teste de conformidade):

1. 🔴 **Conflito com o balanceamento nativo do carregador.** Teison tem modelos com load
   balancing próprio (via TC ou medidor RS-485) e a ABB Terra AC tem gerenciamento local de
   carga embutido. **Se o balanceamento nativo ficar ativo junto com o nosso, haverá dois
   controladores disputando a mesma variável** — o resultado típico é oscilação sustentada.
   Desativar o nativo é item obrigatório do comissionamento (10.4).
2. ⚠️ **ABB Terra AC — sensibilidade a versão de firmware.** Há relatos de que atualizações
   de firmware alteraram o comportamento de `SetChargingProfile` (camadas extras de segurança
   sobre a OCPP 1.6), quebrando gerenciamento de carga que funcionava antes. Consequência
   direta: **a matriz de compatibilidade precisa registrar versão de firmware, não só
   modelo**, e atualização de firmware em campo passa a ser evento controlado, não rotina.
3. **Autel — rigor na validação do perfil.** Há relatos de `PropertyConstraintViolation` em
   `ChargingProfilePurpose` / `chargingProfileKind` com CSMS de terceiros. Nossa construção
   de perfil deve ser mínima e conservadora, com os campos ajustáveis por modelo no driver.
4. Unidade (`A` vs `W`) e presença de corrente por fase em `MeterValues`, por modelo.

### 9.2 Modbus (medidor)

O medidor do ponto de conexão é a entrada mais crítica do sistema — se ele mente, o sistema
sobrecarrega a instalação.

**Medidor homologado na v1: Chint DTSU666**, já em uso pela Inovum. É um medidor DIN
trifásico a 4 fios (3P4W) com RS-485/Modbus RTU, e é o mesmo medidor amplamente distribuído
como acessório de inversores solares no Brasil — o que significa disponibilidade e
familiaridade de campo abundantes. Boa escolha.

#### 9.2.1 Consequência de arquitetura: RS-485 não é Ethernet

🔴 O DTSU666 fala **Modbus RTU sobre RS-485**, não Modbus TCP. O PC fanless precisa de um
**conversor USB↔RS-485** ou de um **gateway Modbus TCP/RTU**. Isso é item de BOM e decisão
de projeto, não detalhe de software:

| Opção | Prós | Contras |
|---|---|---|
| Conversor USB↔RS-485 | Barato, simples | Porta serial pode mudar de nome entre reinícios; USB é elo mecânico frágil |
| Gateway Modbus TCP/RTU | Isolamento galvânico, fica no quadro, PC só usa rede | Mais um dispositivo para alimentar e configurar |

🟡 **Recomendação: gateway TCP/RTU** em instalação definitiva, USB para bancada. O gateway
tira o PC do barramento elétrico e simplifica o diagnóstico.

⚠️ Se for USB, é **obrigatório** fixar o dispositivo por regra `udev` ligada ao número de
série do adaptador. Sem isso, `/dev/ttyUSB0` e `/dev/ttyUSB1` trocam de lugar entre
reinícios e o sistema passa a ler o medidor errado — falha silenciosa, e das piores.

#### 9.2.2 Vantagem: um barramento, vários medidores

RS-485 é multiponto — dezenas de dispositivos no mesmo par trançado, distinguidos por
endereço Modbus. Isso atende ao **Cenário B (7.4) com elegância**: os medidores de
apartamento e o medidor central podem compartilhar o mesmo barramento, cada um com seu
endereço. Não é preciso um canal por medidor.

#### 9.2.3 Drivers declarativos

Cada modelo tem seu mapa de registradores. Solução: **perfis declarativos em arquivo**,
não código — adicionar um medidor vira escrever um YAML e um teste, tarefa que a IA executa
com segurança; escrever código de driver por modelo, não.

```yaml
# drivers/meters/chint_dtsu666.yaml   ⚠️ VALORES A VALIDAR EM BANCADA (ver nota abaixo)
name: Chint DTSU666
protocol: modbus_rtu
serial: { baudrate: 9600, bytesize: 8, parity: N, stopbits: 1 }
addressing:
  note: endereço padrão varia por lote (relatos de 1 e de 254) — descobrir, não assumir
registers:                      # bloco 0x2000 de grandezas instantâneas, float32
  voltage_l1:  { address: 0x2000, type: float32, unit: V }
  voltage_l2:  { address: 0x2002, type: float32, unit: V }
  voltage_l3:  { address: 0x2004, type: float32, unit: V }
  current_l1:  { address: 0x2006, type: float32, unit: A }
  current_l2:  { address: 0x2008, type: float32, unit: A }
  current_l3:  { address: 0x200A, type: float32, unit: A }
  power_total: { address: 0x2012, type: float32, unit: W }
scaling:
  ct_ratio: 1                   # ⚠️ ver 9.2.4
validation:
  current_max_plausible: 1000   # rejeita leitura absurda
  staleness_timeout_s: 5        # ver seção 10
```

> **Nota de honestidade sobre estes valores:** o mapa acima é consistente com as fontes
> públicas que consultei, mas **não consegui validar contra o documento oficial da Chint**
> (o site foi bloqueado pelo proxy de rede deste ambiente). Trate-o como hipótese inicial.
> Isso não é um problema de cronograma: qualquer mapa de registrador precisa ser conferido
> contra o hardware real na Fase 1 de qualquer forma. A Inovum já tem o medidor — a
> validação de bancada resolve em uma tarde.

#### 9.2.4 As três armadilhas do DTSU666

1. 🔴 **Relação de TC (transformador de corrente).** Existem variantes de ligação direta e
   variantes com TC externo. Na versão com TC, o medidor aplica uma relação configurada
   internamente. **Se a relação no medidor não bater com a do nosso driver, todas as
   correntes saem multiplicadas ou divididas por um fator** — e o sistema acredita ter
   margem que não existe. Deve ser verificado ativamente no comissionamento (10.4),
   comparando leitura contra uma carga conhecida.
2. ⚠️ **Sinal / sentido.** É preciso saber se a corrente medida vem com sinal e qual o
   sentido positivo. TC instalado invertido é erro comum e faz o sistema ler consumo como
   injeção. Verificação: ligar uma carga conhecida e conferir o sinal.
3. ⚠️ **3P4W em rede brasileira.** O DTSU666 é um medidor trifásico a quatro fios. Em
   instalação **bifásica** ou em trifásico sem neutro, a interpretação das grandezas muda —
   a fase não usada lê zero (ou lixo) e não se pode tratar isso como "carga zero" sem
   confirmar a topologia declarada em 7.2/11.1.

#### 9.2.5 🔴 Orçamento de varredura Modbus — o limite que aparece na escala real

A recomendação de 9.2.2 ("um barramento, vários medidores") vale para poucos dispositivos.
No caso de referência (7.5), com 19 medidores, ela **já não fecha**. Vale corrigir isso antes
que vire decisão de projeto.

Uma transação Modbus RTU a 9 600 bps, lendo o bloco de grandezas instantâneas, custa:

```
requisição (8 B ≈ 8 ms) + resposta (~33 B ≈ 34 ms)
  + silêncio entre quadros (~4 ms) + tempo de resposta do escravo (10–50 ms)
  ≈ 55–100 ms por medidor
```

| Configuração | Medidores | Varredura completa @ 9 600 | @ 19 200 |
|---|---|---|---|
| Cenário A simples | 1 | ~0,08 s | ~0,05 s |
| **Caso de referência (7.5)** | **19** | **~1,5 s** ❌ | ~0,95 s ⚠️ |
| Com medidor por apartamento | 83 | ~6,6 s ❌❌ | ~4,2 s ❌❌ |

⚠️ **1,5 s de varredura contra um laço de controle de 1 s significa que o laço não fecha** — e
o tempo de reação de 8.5, que é parâmetro de segurança, degrada junto.

**Além disso, há um limite elétrico:** um segmento RS-485 padrão comporta ~32 cargas
unitárias. 83 medidores não cabem em um barramento **de forma alguma**, independente de
velocidade.

**✅ Resolvido pelo plano da Inovum: um gateway Modbus TCP/IP por andar.**

Com 4 medidores por gateway, cada barramento varre em ~0,3 s, e os 16 andares varrem **em
paralelo** sobre Ethernet — o gargalo deixa de existir, e o limite elétrico de cargas por
segmento fica com folga enorme. É a solução certa, e por margem larga.

Isto ajusta a recomendação de 9.2.1: o gateway Modbus TCP/RTU continua sendo a escolha
certa, mas **o número de gateways é função da topologia**, não fixo em um.

Duas observações que sobrevivem ao dimensionamento:

1. 🟡 **Concorrência no gateway.** Um gateway TCP/RTU serializa as requisições no lado
   RS-485, por mais conexões TCP que aceite. O software deve manter **uma conexão por
   gateway** e enfileirar ali, em vez de abrir uma por medidor e presumir paralelismo que
   não existe do outro lado.
2. **Varredura priorizada continua útil**, agora como defesa e não como necessidade: se um
   gateway degradar, os níveis compartilhados (entrada, torre) devem manter cadência.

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

| # | Verificação | Detecta |
|---|---|---|
| 1 | Comunicação Modbus e leitura plausível em repouso | Fiação RS-485, endereço, baud |
| 2 | 🔴 **Relação de TC:** liga carga conhecida e compara com a leitura | TC mal configurado (9.2.4) |
| 3 | ⚠️ **Sinal/sentido do TC** | TC invertido |
| 4 | 🔴 **Mapeamento de fase:** comanda um carregador por vez a corrente conhecida e confirma qual fase subiu no medidor | Fiação ou configuração de fase trocada — o erro mais perigoso e mais comum |
| 5 | 🔴 **Balanceamento nativo do carregador desativado** | Dois controladores disputando a mesma variável (9.1.1) |
| 6 | Carregador respeita `SetChargingProfile`: comanda um valor, mede o resultado | Modelo/firmware sem SmartCharging funcional |
| 7 | 🔴 **Tempo de reação ponta a ponta medido** (comando → corrente real) | Base para dimensionar reserva (8.5) |
| 8 | Fallback de comunicação configurado no carregador | Perda de proteção se o PC cair (10.3) |
| 9 | Maior degrau de carga previsto no circuito (entrada do instalador) | Dimensionamento de reserva no Cenário B (8.5) |
| 10 | Registro assinado do comissionamento | Dossiê e rastreabilidade |

Este assistente é entregável de **v1**, não de v2. É o que permite instalação por
eletricista sem conhecimento do software, e produz a evidência auditável que sustenta a
responsabilidade técnica assumida no projeto.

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

**Cenário canônico obrigatório — o condomínio de referência (7.5).** A topologia de 4 níveis
com 64 carregadores deve rodar em CI, com perfil de carga de horário de pico, verificando:

```yaml
scenario: condominio referencia — pico das 19h
topology:
  entrada: { meter: m0, limit_a: TBD }
  torres:  { count: 2, limit_a: 400, meter_per: torre }
  andares: { count: 8, limit_a: 125, meter_per: andar }
  aptos:   { count: 4, limit_a: 50, charger_max_a: 32 }
load_profile:
  chuveiros_simultaneos_por_andar: 2      # 34 A cada
expect:
  - never: breaker_exceeded            # em NENHUM nó da árvore, em nenhum nível
  - never: setpoint_between_zero_and_six
  - eventually: fair_rotation_within_window   # ninguém starvado além da janela
  - invariant: sweep_time < control_period    # orçamento Modbus (9.2.5)
```

Uma variante **sem medidores de andar** deve ser rodada explicitamente para demonstrar, em
teste, o disparo do disjuntor previsto em 7.5.3 — é o argumento técnico que sustenta a
recomendação dos 19 medidores diante do cliente.

### 15.4 Testes de conformidade por modelo de dispositivo

Para cada carregador e medidor homologado, uma suíte que roda contra o hardware real e
registra o comportamento observado. O resultado vira a **matriz de compatibilidade** —
documento comercial e técnico ao mesmo tempo.

⚠️ **A matriz é indexada por modelo _e versão de firmware_.** O caso da ABB Terra AC (9.1.1),
em que atualização de firmware alterou o comportamento de `SetChargingProfile`, mostra que
"ABB Terra AC funciona" é afirmação sem sentido sem a versão junto.

Campos mínimos por entrada: suporta SmartCharging · unidade (`A`/`W`) · reporta corrente por
fase · tem fallback de comunicação · **tempo de reação medido** (8.5) · balanceamento nativo
que precisa ser desativado · peculiaridades de validação de perfil.

Consequência operacional: **atualização de firmware de carregador em campo é evento
controlado**, precedido de reteste em bancada. Vale escrever isso no procedimento de
instalação, não só no código.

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
| **0 — Fundação** | 3–4 sem | Repositório, CI, esqueleto, modelo de domínio **com hierarquia de medição (7.4)**, montagem da bancada | CI verde; Cenários A e B modeláveis em teste |
| **1 — Simuladores e protocolo** | 8–10 sem | Simuladores de carregador e medidor; OCPP CSMS lendo MeterValues; Modbus lendo medidor real | Um carregador real e um medidor real visíveis na UI, sem controle |
| **2 — Núcleo de DLM** | 10–12 sem | Alocador com water-filling, invariantes I1–I7, amortecimento | Todos os cenários de 15.3 passando; controle real de 2+ carregadores |
| **3 — Comissionamento e UI** | 8 sem | Assistente de comissionamento (10.4), UI de operação e diagnóstico | Instalação executável por eletricista sem apoio |
| **4 — Robustez** | 8–10 sem | Matriz de falhas (10.2) completa, caixa-preta, atualização com rollback | Injeção de falhas sem violar invariantes de segurança |
| **5 — Piloto de campo** | contínuo | 1–2 sites reais da Inovum | 30 dias sem violação de limite; dados para calibrar defaults |

🟢 **O caminho crítico de hardware está resolvido** — a Inovum já possui os três carregadores
e o DTSU666. O que resta montar na Fase 0 é a **bancada**: PC fanless, conversor/gateway
RS-485, e um circuito de carga conhecida para validar TC e mapeamento de fase (10.4). A
Fase 1 continua entregando simuladores, porque desenvolvimento que depende de hardware
ligado é desenvolvimento lento — e, no nosso modelo, desenvolvimento bloqueado.

**Primeira tarefa técnica concreta, com valor imediato:** validar em bancada o mapa de
registradores do DTSU666 (9.2.3) contra o medidor real. É uma tarefa de horas, elimina a
única incerteza factual que sobrou neste documento, e produz o primeiro driver de verdade.

---

## 18. Riscos

| # | Risco | Prob. | Impacto | Mitigação |
|---|---|---|---|---|
| R1 | ⚠️ Falha de controle causa sobrecarga real | Baixa | **Crítico** | Fallback do carregador (10.3); limite estático; invariantes testados; software nunca é a única proteção |
| R2 | Carregadores-alvo não suportam SmartCharging | ~~Média~~ → **Baixa** | Alto | 🟢 **Mitigado:** os três modelos já operam com cFos em campo (9.1.1). Resta caracterizar peculiaridades |
| R2b | ⚠️ **Atualização de firmware quebra `SetChargingProfile`** | **Média** | **Alto** | Matriz por modelo **e firmware** (15.4); atualização como evento controlado |
| R3 | Mapeamento de fase incorreto em campo | Média | **Alto** | Verificação ativa no comissionamento (10.4), não configuração manual |
| R4 | Manutenção por IA acumula dívida até travar | Média | Alto | Monólito simples; cobertura alta; documentar decisões (este doc); recusar complexidade |
| R5 | Veículos não retomam após suspensão | **Alta** | Médio | Evitar suspensão; dwell time longo; documentar por modelo |
| R6 | Hardware de teste atrasa | ~~Média~~ → **Baixa** | Alto | 🟢 Inovum já possui os carregadores e o medidor. Simuladores na Fase 1 mantêm o desacoplamento |
| R7 | Ausência de validação elétrica humana | — | **Crítico** | 🟢 **Resolvido:** responsável técnico definido (técnico registrado, projetos até 800 kVA) |
| R8 | Reuso indevido de código licenciado | Baixa | Alto | Verificação de licença no CI (ADR-04) |
| **R9** | 🔴 **Balanceamento nativo do carregador ativo junto com o nosso** | **Alta** | **Alto** | Dois controladores na mesma variável = oscilação sustentada. Desativação verificada no comissionamento (10.4 item 5) |
| **R10** | 🔴 **Relação de TC do DTSU666 divergente do driver** | **Alta** | **Crítico** | Todas as correntes saem escaladas por um fator; sistema acredita ter margem inexistente. Verificação ativa com carga conhecida (10.4 item 2) |
| **R11** | ⚠️ Degrau de carga (chuveiro) mais rápido que a reação, no Cenário B | Média | **Alto** | Reserva dimensionada pelo maior degrau; tempo de reação medido por modelo; se não fecha, é projeto elétrico, não software (8.5) |
| **R12** | Porta serial USB troca de nome entre reinícios | Média | **Alto** | Falha silenciosa — lê o medidor errado. Regra `udev` por número de série, ou gateway TCP/RTU (9.2.1) |
| **R13** | Nível intermediário sem medidor abre disjuntor | ~~Alta~~ → **Baixa** | Crítico | 🟢 **Mitigado:** plano de 67 medidores cobre entrada, torres e unidades; andar é derivado por soma (7.5.4) |
| **R13b** | ⚠️ **Derivação incompleta superestima a margem do andar** | Média | **Alto** | Novo risco criado pela derivação: um medidor de apartamento obsoleto subestima a soma. Regra de invalidação total, testada (7.5.4) |
| **R14** | Saturação do barramento Modbus | ~~Alta~~ → **Baixa** | Alto | 🟢 **Resolvido:** um gateway TCP/IP por andar, 4 medidores cada, varredura paralela (9.2.5) |
| **R15** | Fila permanente deixa moradores sem carregar | **Alta** | Médio | Problema comercial em condomínio. Rodízio justo com janela e contabilização de energia (8.3) |

---

## 19. Questões em aberto

### 19.0 🟢 Resolvidos nesta versão

| # | Questão | Resolução |
|---|---|---|
| 1 | Responsável técnico | **Técnico registrado da Inovum**, habilitado para projetos até 800 kVA. Elimina R7 |
| 2 | Carregadores | Teison Smart Mini (próprio), ABB Terra AC, Autel — todos Ethernet + RFID + OCPP aberto |
| 3 | Medidor | Chint DTSU666 (RS-485/Modbus RTU) |
| 4 | Solar | **Fora do escopo.** Produto faz DLM de rede: mede o tronco, distribui o excedente |

> **Envelope do produto:** o limite de 800 kVA da habilitação define naturalmente o teto de
> instalação que a Inovum atende com responsabilidade técnica própria. É um teto alto —
> cobre a grande maioria dos condomínios — e serve de baliza para dimensionar os cenários de
> teste. Acima disso, exigiria engenheiro com atribuição maior.

### 19.1 🔴 Bloqueantes remanescentes — antes da Fase 1

1. **Migração da base instalada em cFos.** A Inovum já opera clientes com cFos hoje. O
   produto novo é **substituto** desses sites ou só para instalações novas? A resposta muda
   bastante coisa: substituir cria expectativa de paridade funcional imediata com um produto
   maduro, e exige plano de migração e rollback em cliente ativo. Instalações novas permitem
   escopo menor e piloto controlado. **Recomendo fortemente começar por instalação nova.**
2. **Cenário A ou B primeiro, comercialmente?** O documento assume A (medição central) na
   v1 e B (por apartamento) na v2, com o modelo de dados já generalizado. Confirma?
3. **Conflito de CSMS:** esses carregadores hoje falam com a nuvem do fabricante (Teison,
   ABB, Autel) *além* do cFos? Se sim, o proxy OCPP (ADR-06) sobe de prioridade — um
   carregador OCPP fala com um Central System só.
4. 🔴 **Disjuntor geral e demanda contratada do condomínio de referência (7.5).** Sem esse
   número não dá para dizer quanta recarga o prédio comporta no agregado — e é ele que
   define a promessa comercial do contrato em negociação. Também define se o condomínio é
   Grupo A (questão 9) e, portanto, se o limitador de demanda de 15 min entra na conta.
5. 🔴 **Plano de medição do contrato (7.5.4):** 19 medidores ou apenas o da entrada? Se for
   apenas a entrada, o produto **não pode** prometer proteção dos disjuntores de andar e
   torre, e a alocação nesses níveis terá de ser estática e conservadora. É decisão
   comercial e de projeto elétrico, não de software — mas precisa ser tomada antes da
   proposta.
6. **Configuração elétrica do condomínio:** os apartamentos são monofásicos, bifásicos ou
   trifásicos? Como as unidades estão distribuídas entre as fases do busway? Isso é entrada
   direta do alocador (7.2) e muda a capacidade real de recarga.

### 19.2 🟡 Decisões com default proposto

7. **Conversor RS-485 (9.2.1):** gateway Modbus TCP/RTU em campo, USB em bancada — com o
   **número de gateways definido pela topologia** (9.2.5), não fixo em um.
8. **Proxy OCPP (ADR-06):** projetar na v1, implementar na v2 — sujeito à questão 3.
9. ~~Política de enfileiramento sem rodízio~~ → **revista em 8.3:** rodízio justo passa a
   ser requisito de v1 no perfil condomínio.
10. **Stack de front-end (13):** default sem build pesado.

### 19.3 Perguntas de negócio que afetam a arquitetura

11. **Grupo A ou B?** Condomínios grandes costumam ser Grupo A, com demanda contratada. Se a
    base de clientes for majoritariamente Grupo A, o limitador de demanda de 15 min (11.3)
    provavelmente vale mais que qualquer outra funcionalidade da v2.
12. **Modelo comercial:** vendido junto com o carregador, licença perpétua, ou assinatura?
    Assinatura exige checagem de licenciamento e, portanto, alguma conectividade — o que
    contradiz "100 % local". Precisa ser resolvido antes de fechar a fronteira de rede.
13. **Medidor de apartamento como upgrade vendável (7.5.4)?** Se sim, vira funcionalidade
    de produto (teto liberado por unidade medida), não só opção de instalação.
14. **Quem instala e dá suporte?** Se for rede de parceiros, o assistente de comissionamento
    e a matriz de compatibilidade sobem muito de prioridade.
15. **A Inovum pretende fabricar hardware de EVSE?** Vender o Teison hoje não é o mesmo que
    fabricar. Se um dia for, o ADR-03 (EVerest) deve ser revisitado.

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

## Apêndice B — BOM de referência

**Bancada de desenvolvimento (Fase 0):**

| Item | Observação |
|---|---|
| PC fanless, Ubuntu Server LTS | Alvo de produção; usar o mesmo modelo desde a bancada |
| Chint DTSU666 | Já disponível na Inovum |
| Conversor USB↔RS-485 **e** gateway Modbus TCP/RTU | Testar os dois; decidir a questão 19.2.4 com dado |
| Teison Smart Mini, ABB Terra AC, Autel MaxiCharger | Já disponíveis |
| Circuito de carga conhecida e mensurável | 🔴 **Essencial** — valida relação de TC, sinal e mapeamento de fase (10.4) |
| Simulador de veículo (EV simulator) ou veículo real | Sem carga real no conector, `SetChargingProfile` não é verificável de verdade |

**Instalação em campo — caso de referência 7.5 (2 torres × 8 andares × 4 aptos):**

| Item | Qtd | Observação |
|---|---|---|
| PC fanless, Ubuntu Server | 1 | — |
| DTSU666 na entrada | 1 | Com TC — dimensionar pelo disjuntor geral |
| DTSU666 por torre | 2 | Com TC de 400 A |
| DTSU666 por apartamento | 64 | Faixa de 50 A — verificar se cabe ligação direta |
| **Gateway Modbus TCP/IP** | **16 + 1** | Um por andar; 🟡 recomendado um dedicado a entrada + torres |
| Switch de rede | 1+ | 64 carregadores + 17 gateways em Ethernet |
| VLAN dedicada para energia | — | Seção 16 |

Sem medidor de andar: a carga do andar é a soma dos 4 medidores de apartamento (7.5.4).

⚠️ Os medidores de entrada e de torre são **necessariamente com TC** (acima da faixa de
ligação direta). Os de apartamento, a 50 A, podem admitir ligação direta — 🟡 confirmar na
validação de bancada, porque muda a instalação de 64 pontos. Cada TC é uma relação para
configurar e conferir, o que faz da verificação automática (10.4 item 2) economia de horas.

🟡 O simulador de veículo é o item que costuma ser esquecido e que mais atrasa a Fase 1.
Vale definir cedo se será equipamento comercial ou um veículo da equipe disponível para
testes.

## Apêndice C — Referências

- ABNT NBR 17019:2022 — Instalações elétricas de baixa tensão: alimentação de veículos elétricos
- ABNT NBR 5410 — Instalações elétricas de baixa tensão
- IEC 61851 — Sistema de recarga condutiva para veículos elétricos
- OCPP 1.6 / 2.0.1 — Open Charge Alliance
- Energisa NDU 042; Celesc I-321.0043 — normas de distribuidora para recarga
- `mobilityhouse/ocpp` (MIT); `pymodbus-dev/pymodbus` (BSD-3); `evcc-io/evcc` (MIT, com
  componentes sponsor-gated); `EVerest/EVerest` (Apache-2.0)
- Chint — DTSU666/DSSU666 User Manual e Communication Protocol (mapa de registradores;
  ⚠️ não validado neste documento — ver 9.2.3)
- ABB — *Terra AC Charger OCPP 1.6 Implementation Overview* (FW 1.8.32 / 1.8.34) e
  *Terra AC Wallbox Load Management User Manual*
- Autel — MaxiCharger AC Wallbox, documentação OCPP 1.6J
- Teison — Smart Mini / plataforma OCPP e load balancing
