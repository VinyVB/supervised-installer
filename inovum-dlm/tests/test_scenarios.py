"""Cenários de ponta a ponta, incluindo o condomínio de referência.

Diferente dos invariantes, que verificam propriedades sobre entradas geradas,
aqui são casos concretos com números realistas. Servem como documentação
executável: se a leitura do cenário não bate com a intuição de quem conhece a
instalação, o cenário está errado — ou o software está.
"""

from __future__ import annotations

import pytest

from dlm import (
    Allocation,
    ChargePoint,
    ChargerState,
    DampingConfig,
    DerivedFromChildren,
    DirectMeter,
    LimitSource,
    MeterReading,
    Node,
    Phase,
    Topology,
    WorldSnapshot,
    compute_setpoints,
)

NOW = 10_000.0

# Distribuição das 4 unidades de cada andar entre as fases do busway.
APARTMENT_PHASES = (Phase.L1, Phase.L2, Phase.L3, Phase.L1)

TOWERS = ("A", "B")
FLOORS = range(1, 9)
APARTMENTS = range(1, 5)


# ---------------------------------------------------------------------------
# Construção do condomínio de referência
# ---------------------------------------------------------------------------


def apartment_id(tower: str, floor: int, unit: int) -> str:
    return f"{tower}{floor:02d}{unit}"


def build_condominium(
    entrance_limit_a: float = 800.0,
    tower_limit_a: float = 400.0,
    floor_limit_a: float = 125.0,
    apartment_limit_a: float = 50.0,
    charger_max_a: float = 32.0,
) -> Topology:
    """2 torres × 8 andares × 4 apartamentos = 64 unidades, 4 níveis.

    Plano de medição conforme definido pela Inovum: um medidor por unidade, um
    por torre e um na entrada — 67 no total. O andar **não** tem medidor
    próprio: sua carga é a soma dos 4 medidores de apartamento, o que é válido
    porque o carregador fica depois do medidor da unidade.
    """
    towers: list[Node] = []

    for tower in TOWERS:
        floors: list[Node] = []
        for floor in FLOORS:
            apartments: list[Node] = []
            for unit in APARTMENTS:
                uid = apartment_id(tower, floor, unit)
                phase = APARTMENT_PHASES[unit - 1]
                apartments.append(
                    Node(
                        id=f"apto-{uid}",
                        limits_a={phase: apartment_limit_a},
                        chargers=(
                            ChargePoint(
                                id=f"cp-{uid}",
                                phases=frozenset({phase}),
                                max_a=charger_max_a,
                            ),
                        ),
                        measurement=DirectMeter(f"m-apto-{uid}"),
                    )
                )
            floors.append(
                Node(
                    id=f"andar-{tower}{floor:02d}",
                    limits_a={phase: floor_limit_a for phase in Phase},
                    children=tuple(apartments),
                    measurement=DerivedFromChildren(),
                )
            )
        towers.append(
            Node(
                id=f"torre-{tower}",
                limits_a={phase: tower_limit_a for phase in Phase},
                children=tuple(floors),
                measurement=DirectMeter(f"m-torre-{tower}"),
            )
        )

    return Topology(
        root=Node(
            id="entrada",
            limits_a={phase: entrance_limit_a for phase in Phase},
            children=tuple(towers),
            measurement=DirectMeter("m-entrada"),
        )
    )


def build_snapshot(
    topology: Topology,
    apartment_load_a: dict[str, float],
    charger_draw_a: dict[str, float],
    now_s: float = NOW,
) -> WorldSnapshot:
    """Monta um snapshot fisicamente consistente.

    Os medidores de torre e de entrada são calculados por soma, e não
    arbitrados: um snapshot em que o medidor da torre não bate com a soma dos
    apartamentos testaria uma instalação impossível.
    """
    meters: dict[str, MeterReading] = {}
    chargers: dict[str, ChargerState] = {}

    entrance_total = {phase: 0.0 for phase in Phase}

    for tower in TOWERS:
        tower_total = {phase: 0.0 for phase in Phase}
        for floor in FLOORS:
            for unit in APARTMENTS:
                uid = apartment_id(tower, floor, unit)
                phase = APARTMENT_PHASES[unit - 1]
                other = apartment_load_a.get(uid, 0.0)
                draw = charger_draw_a.get(uid, 0.0)

                # O medidor da unidade vê a carga do apartamento somada à do
                # carregador — ele está a montante de ambos.
                meters[f"m-apto-{uid}"] = MeterReading(
                    currents_a={phase: other + draw}, timestamp_s=now_s
                )
                chargers[f"cp-{uid}"] = ChargerState(
                    charger_id=f"cp-{uid}",
                    wants_charge=True,
                    measured_a=draw,
                )
                tower_total[phase] += other + draw

        meters[f"m-torre-{tower}"] = MeterReading(
            currents_a=dict(tower_total), timestamp_s=now_s
        )
        for phase in Phase:
            entrance_total[phase] += tower_total[phase]

    meters["m-entrada"] = MeterReading(currents_a=entrance_total, timestamp_s=now_s)
    return WorldSnapshot(now_s=now_s, meters=meters, chargers=chargers)


def assert_no_breaker_exceeded(topology: Topology, allocation: Allocation) -> None:
    """Nenhum disjuntor da árvore é excedido, em nenhuma fase."""
    for node in topology.nodes():
        diagnostics = allocation.nodes[node.id]
        for phase, limit in node.limits_a.items():
            charging = sum(
                allocation.current_of(charger.id)
                for charger in node.chargers_below()
                if phase in charger.phases
            )
            total = charging + diagnostics.other_load_a[phase]
            assert total <= limit + 1e-6, (
                f"{node.id} fase {phase.value}: {total:.1f} A excede o "
                f"disjuntor de {limit:.0f} A "
                f"(recarga {charging:.1f} A + outras cargas "
                f"{diagnostics.other_load_a[phase]:.1f} A)"
            )


# ---------------------------------------------------------------------------
# Cenário: pico das 19 h
# ---------------------------------------------------------------------------


def peak_evening_load() -> dict[str, float]:
    """2 dos 4 apartamentos de cada andar com chuveiro; os demais em carga base."""
    load: dict[str, float] = {}
    for tower in TOWERS:
        for floor in FLOORS:
            for unit in APARTMENTS:
                uid = apartment_id(tower, floor, unit)
                load[uid] = 34.0 if unit in (1, 2) else 5.0
    return load


def test_peak_evening_respects_every_breaker() -> None:
    """64 carros carregando às 19 h, com 16 chuveiros ligados por torre."""
    topology = build_condominium()
    snapshot = build_snapshot(topology, peak_evening_load(), charger_draw_a={})

    allocation = compute_setpoints(topology, snapshot)

    assert_no_breaker_exceeded(topology, allocation)


def test_peak_evening_apartment_breaker_limits_the_charger() -> None:
    """O apartamento com chuveiro cede corrente ao chuveiro, não ao carro.

    Disjuntor de 50 A, chuveiro puxando 34 A: sobram 16 A para o carregador,
    bem abaixo dos 32 A nominais. É o comportamento correto — e é a razão de o
    carregador ser alimentado depois do medidor da unidade.
    """
    topology = build_condominium()
    snapshot = build_snapshot(topology, peak_evening_load(), charger_draw_a={})

    allocation = compute_setpoints(topology, snapshot)

    with_shower = allocation.current_of("cp-A011")  # 34 A de chuveiro
    assert with_shower <= 16.0 + 1e-6


def test_peak_evening_queues_when_tower_saturates() -> None:
    """Com a torre saturada, alguém precisa esperar — e quem carrega, carrega ≥ 6 A.

    É a faixa proibida da IEC 61851 em ação: não existe dividir a sobra em
    fatias de 3 A para todo mundo.
    """
    topology = build_condominium()
    snapshot = build_snapshot(topology, peak_evening_load(), charger_draw_a={})

    allocation = compute_setpoints(topology, snapshot)

    suspended = [
        setpoint
        for setpoint in allocation.setpoints.values()
        if setpoint.current_a == 0.0
    ]
    charging = [
        setpoint
        for setpoint in allocation.setpoints.values()
        if setpoint.current_a > 0.0
    ]

    assert suspended, "esperava fila: a torre não comporta 64 carros no pico"
    assert all(setpoint.current_a >= 6.0 for setpoint in charging)
    assert all(
        setpoint.source
        in (LimitSource.SUSPENDED_ROTATION, LimitSource.SUSPENDED_INSUFFICIENT)
        for setpoint in suspended
    )


def test_every_setpoint_carries_a_justification() -> None:
    """Todo setpoint diz por que é o que é — é o que torna o campo diagnosticável."""
    topology = build_condominium()
    snapshot = build_snapshot(topology, peak_evening_load(), charger_draw_a={})

    allocation = compute_setpoints(topology, snapshot)

    assert len(allocation.setpoints) == 64
    for setpoint in allocation.setpoints.values():
        assert isinstance(setpoint.source, LimitSource)


# ---------------------------------------------------------------------------
# Cenário: redistribuição entre andares
# ---------------------------------------------------------------------------


def test_load_on_one_floor_frees_current_for_the_others() -> None:
    """Quando um andar consome mais, o excedente reaparece na torre.

    O comportamento descrito pela Inovum: se um andar tem sua potência
    reduzida, o excedente é redistribuído aos demais veículos. Ele não é
    redistribuído *dentro* do andar carregado — lá o gargalo é local — mas volta
    à torre e é reofertado aos outros andares pelo water-filling.
    """
    topology = build_condominium()

    calm = {
        apartment_id(t, f, u): 5.0 for t in TOWERS for f in FLOORS for u in APARTMENTS
    }
    allocation_calm = compute_setpoints(topology, build_snapshot(topology, calm, {}))

    # O andar A01 fica pesado; os demais seguem iguais.
    busy = dict(calm)
    for unit in APARTMENTS:
        busy[apartment_id("A", 1, unit)] = 40.0
    allocation_busy = compute_setpoints(topology, build_snapshot(topology, busy, {}))

    def tower_charging(allocation: Allocation, tower: str) -> float:
        return sum(
            allocation.current_of(f"cp-{apartment_id(tower, f, u)}")
            for f in FLOORS
            for u in APARTMENTS
        )

    def floor_charging(allocation: Allocation, tower: str, floor: int) -> float:
        return sum(
            allocation.current_of(f"cp-{apartment_id(tower, floor, u)}")
            for u in APARTMENTS
        )

    # O andar sobrecarregado cede corrente...
    assert floor_charging(allocation_busy, "A", 1) < floor_charging(
        allocation_calm, "A", 1
    )
    # ...e a torre B, que não foi afetada, não é penalizada por isso.
    # Comparação com tolerância: o water-filling acumula erro de ponto
    # flutuante ao longo das iterações, e exigir igualdade exata testaria a
    # aritmética do Python, não o comportamento do alocador.
    assert tower_charging(allocation_busy, "B") == pytest.approx(
        tower_charging(allocation_calm, "B")
    )

    assert_no_breaker_exceeded(topology, allocation_busy)


# ---------------------------------------------------------------------------
# Cenário: falha de medição
# ---------------------------------------------------------------------------


def test_stale_apartment_meter_invalidates_the_derived_floor() -> None:
    """Um medidor de apartamento obsoleto cega o andar inteiro.

    A carga do andar é derivada da soma dos 4 apartamentos. Faltando uma
    parcela, a soma fica subestimada — o erro aponta na direção perigosa
    (margem aparente maior que a real). Por isso a derivação incompleta é
    tratada como inválida, e não como parcial.
    """
    topology = build_condominium()
    load = {
        apartment_id(t, f, u): 5.0 for t in TOWERS for f in FLOORS for u in APARTMENTS
    }
    snapshot = build_snapshot(topology, load, {})

    stale_meters = dict(snapshot.meters)
    stale_meters["m-apto-A011"] = MeterReading(
        currents_a={Phase.L1: 5.0}, timestamp_s=NOW - 60.0
    )
    degraded = WorldSnapshot(
        now_s=NOW, meters=stale_meters, chargers=snapshot.chargers
    )

    allocation = compute_setpoints(topology, degraded)

    assert not allocation.nodes["apto-A011"].measurement_valid
    assert not allocation.nodes["andar-A01"].measurement_valid
    # O andar vizinho, com todos os medidores em dia, segue medido.
    assert allocation.nodes["andar-A02"].measurement_valid
    # E a instalação continua dentro dos limites estruturais.
    assert_no_breaker_exceeded(topology, allocation)


def test_blind_node_falls_back_to_static_limit_not_to_unlimited() -> None:
    """Sem medição, o nó degrada para o limite estático — nunca para 'sem limite'."""
    charger = ChargePoint(id="cp1", phases=frozenset({Phase.L1}), max_a=32.0)
    topology = Topology(
        root=Node(
            id="entrada",
            limits_a={Phase.L1: 20.0},
            chargers=(charger,),
            measurement=DirectMeter("m1"),
        )
    )
    snapshot = WorldSnapshot(
        now_s=NOW,
        meters={"m1": MeterReading({Phase.L1: 0.0}, timestamp_s=NOW - 3600.0)},
        chargers={"cp1": ChargerState("cp1", wants_charge=True, measured_a=0.0)},
    )

    allocation = compute_setpoints(topology, snapshot)

    assert allocation.current_of("cp1") == 20.0
    assert allocation.setpoints["cp1"].source is LimitSource.FALLBACK_STALE


# ---------------------------------------------------------------------------
# Cenário: bifásico (topologia brasileira)
# ---------------------------------------------------------------------------


def test_two_phase_charger_loads_both_phases() -> None:
    """Um carregador bifásico consome a mesma corrente em duas fases.

    Ferramentas desenhadas para o padrão europeu costumam assumir carga
    equilibrada e erram aqui. O carregador bifásico de 32 A abaixo é limitado
    pela fase mais apertada, não pela média das duas.
    """
    topology = Topology(
        root=Node(
            id="entrada",
            limits_a={Phase.L1: 40.0, Phase.L2: 15.0},
            chargers=(
                ChargePoint(
                    id="cp-bi", phases=frozenset({Phase.L1, Phase.L2}), max_a=32.0
                ),
            ),
            measurement=DirectMeter("m1"),
        )
    )
    snapshot = WorldSnapshot(
        now_s=NOW,
        meters={"m1": MeterReading({Phase.L1: 0.0, Phase.L2: 0.0}, timestamp_s=NOW)},
        chargers={"cp-bi": ChargerState("cp-bi", wants_charge=True, measured_a=0.0)},
    )

    allocation = compute_setpoints(topology, snapshot)

    assert allocation.current_of("cp-bi") == 15.0


# ---------------------------------------------------------------------------
# Cenário: amortecimento
# ---------------------------------------------------------------------------


def _single_charger_case(
    limit_a: float, other_load_a: float, measured_a: float
) -> tuple[Topology, WorldSnapshot]:
    topology = Topology(
        root=Node(
            id="entrada",
            limits_a={Phase.L1: limit_a},
            chargers=(ChargePoint(id="cp1", phases=frozenset({Phase.L1}), max_a=32.0),),
            measurement=DirectMeter("m1"),
        )
    )
    snapshot = WorldSnapshot(
        now_s=NOW,
        meters={
            "m1": MeterReading(
                {Phase.L1: other_load_a + measured_a}, timestamp_s=NOW
            )
        },
        chargers={"cp1": ChargerState("cp1", wants_charge=True, measured_a=measured_a)},
    )
    return topology, snapshot


def test_increase_is_ramped_but_reduction_is_immediate() -> None:
    """A assimetria de §8.4: subir é otimização, descer é proteção."""
    config = DampingConfig(deadband_a=1.0, ramp_up_a_per_s=1.0)

    # Subida: de 10 A para 32 A, mas a rampa só permite +1 A neste ciclo.
    topology, snapshot = _single_charger_case(
        limit_a=32.0, other_load_a=0.0, measured_a=10.0
    )
    rising = compute_setpoints(
        topology, snapshot, previous_a={"cp1": 10.0}, config=config, dt_s=1.0
    )
    assert rising.current_of("cp1") == 11.0
    assert rising.setpoints["cp1"].source is LimitSource.RAMP

    # Descida: a carga da casa saltou e só restam 8 A. Aplica de uma vez.
    topology, snapshot = _single_charger_case(
        limit_a=32.0, other_load_a=24.0, measured_a=10.0
    )
    falling = compute_setpoints(
        topology, snapshot, previous_a={"cp1": 10.0}, config=config, dt_s=1.0
    )
    assert falling.current_of("cp1") == 8.0
    assert falling.setpoints["cp1"].source is not LimitSource.RAMP


def test_small_increase_is_ignored_by_the_deadband() -> None:
    config = DampingConfig(deadband_a=2.0, ramp_up_a_per_s=10.0)
    topology, snapshot = _single_charger_case(
        limit_a=21.0, other_load_a=0.0, measured_a=20.0
    )

    allocation = compute_setpoints(
        topology, snapshot, previous_a={"cp1": 20.0}, config=config, dt_s=1.0
    )

    assert allocation.current_of("cp1") == 20.0
    assert allocation.setpoints["cp1"].source is LimitSource.DEADBAND


def test_resume_waits_for_dwell_then_jumps_past_the_forbidden_band() -> None:
    """Retomada respeita o dwell e salta direto para o alvo.

    Subir em rampa a partir de zero passaria pela faixa proibida entre 0 e 6 A,
    onde nenhuma corrente é válida.
    """
    config = DampingConfig(resume_dwell_s=300.0, ramp_up_a_per_s=1.0)
    topology = Topology(
        root=Node(
            id="entrada",
            limits_a={Phase.L1: 32.0},
            chargers=(ChargePoint(id="cp1", phases=frozenset({Phase.L1}), max_a=32.0),),
            measurement=DirectMeter("m1"),
        )
    )

    def snapshot_with(suspended_since: float) -> WorldSnapshot:
        return WorldSnapshot(
            now_s=NOW,
            meters={"m1": MeterReading({Phase.L1: 0.0}, timestamp_s=NOW)},
            chargers={
                "cp1": ChargerState(
                    "cp1",
                    wants_charge=True,
                    measured_a=0.0,
                    suspended_since_s=suspended_since,
                )
            },
        )

    too_soon = compute_setpoints(
        topology, snapshot_with(NOW - 60.0), previous_a={"cp1": 0.0}, config=config
    )
    assert too_soon.current_of("cp1") == 0.0
    assert too_soon.setpoints["cp1"].source is LimitSource.DWELL_HOLD

    elapsed = compute_setpoints(
        topology, snapshot_with(NOW - 600.0), previous_a={"cp1": 0.0}, config=config
    )
    assert elapsed.current_of("cp1") == 32.0


# ---------------------------------------------------------------------------
# Cenário: rodízio
# ---------------------------------------------------------------------------


def test_rotation_suspends_whoever_already_received_more_energy() -> None:
    """Em disputa, quem já carregou mais cede a vez.

    É o mecanismo que impede que os mesmos moradores fiquem permanentemente
    parados enquanto outros carregam — problema comercial antes de ser técnico,
    num condomínio com 4× de sobrescrição.
    """
    chargers = tuple(
        ChargePoint(id=f"cp{i}", phases=frozenset({Phase.L1}), max_a=32.0)
        for i in range(3)
    )
    topology = Topology(
        root=Node(
            id="entrada",
            limits_a={Phase.L1: 13.0},  # cabem dois a 6 A, não três
            chargers=chargers,
            measurement=DirectMeter("m1"),
        )
    )
    snapshot = WorldSnapshot(
        now_s=NOW,
        meters={"m1": MeterReading({Phase.L1: 0.0}, timestamp_s=NOW)},
        chargers={
            "cp0": ChargerState("cp0", True, measured_a=0.0, energy_wh_window=1_000.0),
            "cp1": ChargerState("cp1", True, measured_a=0.0, energy_wh_window=9_000.0),
            "cp2": ChargerState("cp2", True, measured_a=0.0, energy_wh_window=2_000.0),
        },
    )

    allocation = compute_setpoints(topology, snapshot)

    assert allocation.current_of("cp1") == 0.0, "quem mais carregou deveria ceder a vez"
    assert allocation.current_of("cp0") >= 6.0
    assert allocation.current_of("cp2") >= 6.0
