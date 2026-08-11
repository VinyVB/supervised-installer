"""Modelo de domínio do núcleo de DLM.

Todos os tipos aqui são imutáveis e livres de I/O. O núcleo recebe uma
`Topology` (configuração, vinda da interface) e um `WorldSnapshot` (medições do
instante) e devolve uma `Allocation`. Nada neste módulo lê relógio, rede ou
disco — o tempo entra como parâmetro.

Convenções de unidade: correntes em ampères (A), tempos em segundos, energia em
watt-hora (Wh).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterator, Mapping

__all__ = [
    "Phase",
    "PHASES",
    "PhaseCurrents",
    "ChargePoint",
    "DirectMeter",
    "DerivedFromChildren",
    "Measurement",
    "Node",
    "Topology",
    "MeterReading",
    "ChargerState",
    "WorldSnapshot",
    "LimitSource",
    "ChargerSetpoint",
    "NodeDiagnostics",
    "Allocation",
    "DampingConfig",
]


class Phase(Enum):
    """Fase elétrica. Nomes conforme a convenção usada no comissionamento."""

    L1 = "L1"
    L2 = "L2"
    L3 = "L3"


PHASES: tuple[Phase, ...] = (Phase.L1, Phase.L2, Phase.L3)

#: Grandeza por fase. Ausência de uma fase significa "não aplicável" — o que é
#: diferente de zero. Uma instalação bifásica não tem L3, e tratar isso como
#: "carga zero em L3" seria um erro de modelagem (ver arquitetura §7.2).
PhaseCurrents = Mapping[Phase, float]


# ---------------------------------------------------------------------------
# Configuração (vem da interface, não é medida)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChargePoint:
    """Um ponto de recarga controlável.

    `phases` declara de quais fases o carregador puxa corrente simultaneamente:
    uma fase (monofásico), duas (bifásico — comum no Brasil) ou três. Uma
    corrente alocada de I ampères consome I em *cada* fase do conjunto.
    """

    id: str
    phases: frozenset[Phase]
    max_a: float
    min_a: float = 6.0
    """Corrente mínima de recarga. Abaixo disso é preciso suspender, nunca
    reduzir — IEC 61851. Ver arquitetura §8.3."""

    priority: int = 0
    """Maior valor = maior prioridade. Classes superiores são atendidas até o
    máximo antes de a classe seguinte receber qualquer corrente."""

    def __post_init__(self) -> None:
        if not self.phases:
            raise ValueError(f"{self.id}: carregador precisa de ao menos uma fase")
        if self.min_a <= 0:
            raise ValueError(f"{self.id}: min_a deve ser positivo")
        if self.max_a < self.min_a:
            raise ValueError(f"{self.id}: max_a ({self.max_a}) < min_a ({self.min_a})")


@dataclass(frozen=True)
class DirectMeter:
    """A carga total do nó é lida diretamente de um medidor físico."""

    meter_id: str


@dataclass(frozen=True)
class DerivedFromChildren:
    """A carga total do nó é a soma das cargas dos filhos.

    É o caso do andar no projeto de referência: não há medidor no barramento do
    andar, mas há um medidor por apartamento, e o carregador fica *depois* do
    medidor da unidade — então a soma dos 4 medidores é a carga do andar.

    ⚠️ Derivação é mais frágil que medição direta: se qualquer filho estiver com
    leitura obsoleta, a soma fica subestimada, o que aponta na direção
    perigosa (headroom aparente maior que o real). Por isso a regra de
    obsolescência trata a derivação como inválida se *qualquer* parcela faltar
    (ver `headroom.py`).
    """


Measurement = DirectMeter | DerivedFromChildren


@dataclass(frozen=True)
class Node:
    """Nó da árvore elétrica: entrada, torre, andar, apartamento.

    Um nó restringe a soma das correntes de todos os carregadores abaixo dele,
    fase a fase. A restrição é *dinâmica* quando o nó tem medição (a carga não
    ligada a recarga é descontada do limite) e *estática* quando não tem.
    """

    id: str
    limits_a: PhaseCurrents
    """Limite estrutural por fase — disjuntor, cabo ou demanda contratada.
    Valor de configuração, informado pelo responsável técnico."""

    children: tuple[Node, ...] = ()
    chargers: tuple[ChargePoint, ...] = ()
    measurement: Measurement | None = None
    reserve_a: float = 0.0
    """Folga mantida abaixo do limite. Em nós que compartilham disjuntor com
    cargas em degrau (chuveiro), dimensionar pelo maior degrau esperado, não
    por percentual — ver arquitetura §8.5."""

    assumed_other_load_a: PhaseCurrents | None = None
    """Carga não-recarga presumida quando o nó não tem medição válida.

    ⚠️ Este é um parâmetro de segurança, não de desempenho: é o que o sistema
    assume estar consumindo o disjuntor quando está cego. `None` significa zero
    presumido, que é a hipótese *otimista* — aceitável apenas em nó cuja carga
    seja exclusivamente de recarga.
    """

    def __post_init__(self) -> None:
        if self.reserve_a < 0:
            raise ValueError(f"{self.id}: reserve_a não pode ser negativo")
        if isinstance(self.measurement, DerivedFromChildren) and not self.children:
            raise ValueError(
                f"{self.id}: medição derivada exige nós filhos com medição própria"
            )

    def walk(self) -> Iterator[Node]:
        """Percorre este nó e todos os descendentes, em ordem determinística."""
        yield self
        for child in self.children:
            yield from child.walk()

    def chargers_below(self) -> tuple[ChargePoint, ...]:
        """Todos os carregadores neste nó e abaixo dele."""
        found: list[ChargePoint] = list(self.chargers)
        for child in self.children:
            found.extend(child.chargers_below())
        return tuple(found)


@dataclass(frozen=True)
class Topology:
    """A instalação inteira, a partir do ponto de conexão."""

    root: Node

    def __post_init__(self) -> None:
        seen_nodes: set[str] = set()
        seen_chargers: set[str] = set()
        for node in self.root.walk():
            if node.id in seen_nodes:
                raise ValueError(f"id de nó duplicado: {node.id}")
            seen_nodes.add(node.id)
            for charger in node.chargers:
                if charger.id in seen_chargers:
                    raise ValueError(f"id de carregador duplicado: {charger.id}")
                seen_chargers.add(charger.id)

    def nodes(self) -> tuple[Node, ...]:
        return tuple(self.root.walk())

    def chargers(self) -> tuple[ChargePoint, ...]:
        return self.root.chargers_below()


# ---------------------------------------------------------------------------
# Snapshot do mundo (medido)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MeterReading:
    """Leitura de um medidor, com o instante em que foi obtida.

    O timestamp é do momento da *leitura*, não do processamento: é ele que
    determina se a medição ainda é válida (ver `staleness_timeout_s`).
    """

    currents_a: PhaseCurrents
    timestamp_s: float


@dataclass(frozen=True)
class ChargerState:
    """Estado observado de um carregador, vindo do OCPP."""

    charger_id: str
    wants_charge: bool
    """Veículo conectado e disposto a carregar. Distingue `SuspendedEVSE`
    (nós suspendemos) de `SuspendedEV` (o carro parou sozinho) — reservar
    corrente para um carro que não vai usá-la é desperdício (arquitetura §7.3)."""

    measured_a: float
    """Corrente real por fase, medida. ⚠️ Sempre trabalhar com a corrente medida,
    nunca com a comandada: o veículo leva segundos para obedecer."""

    energy_wh_window: float = 0.0
    """Energia entregue na janela de rodízio corrente. Base da política de
    justiça: em disputa, quem já recebeu mais cede a vez (arquitetura §8.3)."""

    suspended_since_s: float | None = None
    """Instante em que foi suspenso, para o dwell time de retomada."""


@dataclass(frozen=True)
class WorldSnapshot:
    """Fotografia imutável do instante. Entrada do núcleo."""

    now_s: float
    meters: Mapping[str, MeterReading] = field(default_factory=dict)
    chargers: Mapping[str, ChargerState] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Saída
# ---------------------------------------------------------------------------


class LimitSource(Enum):
    """Por que um carregador recebeu a corrente que recebeu.

    Não é telemetria opcional: é o que torna o sistema diagnosticável em campo
    por quem não escreveu o código (arquitetura §6.1).
    """

    CHARGER_MAX = "limite do próprio carregador"
    NODE_PHASE = "limite de fase de um nó acima"
    SUSPENDED_INSUFFICIENT = "suspenso: margem abaixo da corrente mínima"
    SUSPENDED_ROTATION = "suspenso: cedeu a vez no rodízio"
    NOT_CHARGING = "veículo não solicita recarga"
    DWELL_HOLD = "aguardando dwell time para retomar"
    RAMP = "subindo em rampa"
    DEADBAND = "variação abaixo da banda morta"
    FALLBACK_STALE = "medição obsoleta: limite estático de segurança"


@dataclass(frozen=True)
class ChargerSetpoint:
    charger_id: str
    current_a: float
    """0.0 significa suspenso. Nunca há valor entre 0 e `min_a`."""

    source: LimitSource
    detail: str = ""
    """Complemento legível — por exemplo, qual nó e qual fase travaram."""


@dataclass(frozen=True)
class NodeDiagnostics:
    node_id: str
    headroom_a: PhaseCurrents
    other_load_a: PhaseCurrents
    measurement_valid: bool


@dataclass(frozen=True)
class Allocation:
    setpoints: Mapping[str, ChargerSetpoint]
    nodes: Mapping[str, NodeDiagnostics]

    def current_of(self, charger_id: str) -> float:
        return self.setpoints[charger_id].current_a


# ---------------------------------------------------------------------------
# Parâmetros de amortecimento
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DampingConfig:
    """Amortecimento do laço. Ver arquitetura §8.4.

    ⚠️ A assimetria entre subida e descida é regra de segurança, não ajuste
    fino: subir corrente é otimização e pode esperar; descer é proteção e nunca
    pode ser adiada. Nenhum parâmetro aqui atrasa uma redução.
    """

    deadband_a: float = 1.0
    """Aumentos menores que isto são ignorados. Não se aplica a reduções."""

    ramp_up_a_per_s: float = 1.0
    """Taxa máxima de subida. Não se aplica a reduções nem à retomada a partir
    de suspensão (que salta direto para a corrente mínima, para não passar pela
    faixa proibida entre 0 e `min_a`)."""

    resume_dwell_s: float = 300.0
    """Tempo mínimo suspenso antes de poder retomar. Longo por projeto: alguns
    veículos não retomam sozinhos, então suspender tem custo real."""

    staleness_timeout_s: float = 5.0
    """Acima disto, a leitura de um medidor é considerada inválida e o nó
    correspondente degrada para o limite estático."""

    def __post_init__(self) -> None:
        for name in (
            "deadband_a",
            "ramp_up_a_per_s",
            "resume_dwell_s",
            "staleness_timeout_s",
        ):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} não pode ser negativo")
