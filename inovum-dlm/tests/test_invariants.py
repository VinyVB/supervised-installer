"""Invariantes de segurança do núcleo de DLM.

Estes testes são a compensação pela ausência de revisão humana de engenharia
(arquitetura §4.1 e §15.1). Não verificam "o resultado esperado" de um caso: eles
verificam propriedades que precisam valer para *qualquer* topologia e *qualquer*
snapshot, contra entradas geradas automaticamente.

I2, I6 e I7 são invariantes de segurança elétrica. Quebrá-los não é regressão de
funcionalidade — é risco físico. Nenhum deles deve ser relaxado sem revisão do
responsável técnico.
"""

from __future__ import annotations

import math

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from dlm import (
    ChargePoint,
    ChargerState,
    DampingConfig,
    DirectMeter,
    LimitSource,
    MeterReading,
    Node,
    Phase,
    Topology,
    WorldSnapshot,
    compute_setpoints,
)

TOLERANCE = 1e-6

PHASE_SETS = [
    frozenset({Phase.L1}),
    frozenset({Phase.L2}),
    frozenset({Phase.L3}),
    frozenset({Phase.L1, Phase.L2}),  # bifásico — comum no Brasil
    frozenset({Phase.L1, Phase.L2, Phase.L3}),
]

currents = st.floats(min_value=0.0, max_value=250.0, allow_nan=False, allow_infinity=False)


def _limits(draw: st.DrawFn, ceiling: float) -> dict[Phase, float]:
    return {
        phase: draw(st.floats(0.0, ceiling, allow_nan=False, allow_infinity=False))
        for phase in (Phase.L1, Phase.L2, Phase.L3)
    }


@st.composite
def installations(draw: st.DrawFn) -> tuple[Topology, WorldSnapshot]:
    """Gera uma instalação de 3 níveis com medição e cargas aleatórias.

    Os limites são propositalmente apertados em relação à soma dos carregadores,
    para que as restrições realmente travem — uma topologia folgada não
    exercitaria o alocador.
    """
    n_mid = draw(st.integers(1, 3))
    charger_seq = 0
    mid_nodes: list[Node] = []
    meters: dict[str, MeterReading] = {}
    charger_states: dict[str, ChargerState] = {}
    now = 1000.0

    for mid_idx in range(n_mid):
        n_leaf = draw(st.integers(1, 3))
        leaves: list[Node] = []

        for leaf_idx in range(n_leaf):
            # Dentro de um mesmo nó folha, os carregadores compartilham fases e
            # corrente máxima, variando apenas a prioridade. Isso os torna
            # diretamente comparáveis, o que é o que permite enunciar I4 de
            # forma verificável — dois carregadores sujeitos exatamente às
            # mesmas restrições. Folhas diferentes seguem com perfis diferentes.
            leaf_phases = draw(st.sampled_from(PHASE_SETS))
            leaf_max_a = draw(st.floats(6.0, 32.0, allow_nan=False))

            chargers: list[ChargePoint] = []
            for _ in range(draw(st.integers(0, 2))):
                max_a = leaf_max_a
                charger = ChargePoint(
                    id=f"cp{charger_seq}",
                    phases=leaf_phases,
                    max_a=max_a,
                    min_a=6.0,
                    priority=draw(st.integers(0, 2)),
                )
                chargers.append(charger)
                charger_states[charger.id] = ChargerState(
                    charger_id=charger.id,
                    wants_charge=draw(st.booleans()),
                    measured_a=draw(st.floats(0.0, max_a, allow_nan=False)),
                    energy_wh_window=draw(st.floats(0.0, 50_000.0, allow_nan=False)),
                )
                charger_seq += 1

            leaf_id = f"leaf{mid_idx}_{leaf_idx}"
            measurement = None
            if draw(st.booleans()):
                meter_id = f"m_{leaf_id}"
                measurement = DirectMeter(meter_id)
                # Parte das leituras nasce obsoleta, para exercitar o modo
                # degradado junto com o normal.
                age = draw(st.sampled_from([0.0, 0.5, 30.0]))
                meters[meter_id] = MeterReading(
                    currents_a=_limits(draw, 120.0), timestamp_s=now - age
                )

            leaves.append(
                Node(
                    id=leaf_id,
                    limits_a=_limits(draw, 60.0),
                    chargers=tuple(chargers),
                    measurement=measurement,
                    reserve_a=draw(st.floats(0.0, 3.0, allow_nan=False)),
                )
            )

        mid_id = f"mid{mid_idx}"
        mid_measurement = None
        if draw(st.booleans()):
            meter_id = f"m_{mid_id}"
            mid_measurement = DirectMeter(meter_id)
            meters[meter_id] = MeterReading(
                currents_a=_limits(draw, 200.0), timestamp_s=now
            )

        mid_nodes.append(
            Node(
                id=mid_id,
                limits_a=_limits(draw, 150.0),
                children=tuple(leaves),
                measurement=mid_measurement,
            )
        )

    root_meter = MeterReading(currents_a=_limits(draw, 300.0), timestamp_s=now)
    meters["m_root"] = root_meter
    root = Node(
        id="root",
        limits_a=_limits(draw, 400.0),
        children=tuple(mid_nodes),
        measurement=DirectMeter("m_root"),
    )

    snapshot = WorldSnapshot(now_s=now, meters=meters, chargers=charger_states)
    return Topology(root=root), snapshot


HYPOTHESIS_SETTINGS = settings(
    max_examples=300,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


# ---------------------------------------------------------------------------
# I1 — nenhuma restrição de nó/fase é excedida
# ---------------------------------------------------------------------------


@given(installations())
@HYPOTHESIS_SETTINGS
def test_i1_never_exceeds_node_phase_headroom(
    installation: tuple[Topology, WorldSnapshot],
) -> None:
    topology, snapshot = installation
    allocation = compute_setpoints(topology, snapshot)

    for node in topology.nodes():
        headroom = allocation.nodes[node.id].headroom_a
        for phase, available in headroom.items():
            allocated = sum(
                allocation.current_of(charger.id)
                for charger in node.chargers_below()
                if phase in charger.phases
            )
            assert allocated <= available + TOLERANCE, (
                f"nó {node.id} fase {phase.value}: alocado {allocated:.3f} A "
                f"acima da margem {available:.3f} A"
            )


# ---------------------------------------------------------------------------
# I2 — corrente é 0 ou está em [min_a, max_a]; nunca na faixa proibida
# (segurança: IEC 61851 não admite recarga abaixo de 6 A)
# ---------------------------------------------------------------------------


@given(installations())
@HYPOTHESIS_SETTINGS
def test_i2_never_between_zero_and_minimum(
    installation: tuple[Topology, WorldSnapshot],
) -> None:
    topology, snapshot = installation
    allocation = compute_setpoints(topology, snapshot)

    for charger in topology.chargers():
        current = allocation.current_of(charger.id)
        assert current >= -TOLERANCE
        assert current <= charger.max_a + TOLERANCE
        in_forbidden_band = TOLERANCE < current < charger.min_a - TOLERANCE
        assert not in_forbidden_band, (
            f"{charger.id}: {current:.3f} A está entre zero e a corrente mínima "
            f"de {charger.min_a:g} A — o carregador precisaria ser suspenso"
        )


# ---------------------------------------------------------------------------
# I3 — quem não pede recarga não recebe corrente
# ---------------------------------------------------------------------------


@given(installations())
@HYPOTHESIS_SETTINGS
def test_i3_idle_chargers_get_nothing(
    installation: tuple[Topology, WorldSnapshot],
) -> None:
    topology, snapshot = installation
    allocation = compute_setpoints(topology, snapshot)

    for charger in topology.chargers():
        state = snapshot.chargers[charger.id]
        if not state.wants_charge:
            assert allocation.current_of(charger.id) == 0.0
            assert allocation.setpoints[charger.id].source is LimitSource.NOT_CHARGING


# ---------------------------------------------------------------------------
# I4 — prioridade é respeitada entre carregadores sujeitos às mesmas restrições
# ---------------------------------------------------------------------------
#
# Enunciado com cuidado: prioridade ordena o acesso a um recurso *disputado*.
# Ela não promete nada entre carregadores presos a gargalos diferentes — se o
# carregador de alta prioridade está limitado pelo disjuntor do próprio
# apartamento, suspender um carregador de baixa prioridade em outra torre não
# libera corrente para ele. A comparação só faz sentido entre pares que
# enfrentam exatamente o mesmo conjunto de restrições, que é o caso de dois
# carregadores no mesmo nó folha com mesmas fases e mesmo máximo.


@given(installations())
@HYPOTHESIS_SETTINGS
def test_i4_priority_is_monotonic(
    installation: tuple[Topology, WorldSnapshot],
) -> None:
    topology, snapshot = installation
    allocation = compute_setpoints(topology, snapshot)

    for node in topology.nodes():
        for high in node.chargers:
            for low in node.chargers:
                if high.priority <= low.priority:
                    continue
                if not (
                    snapshot.chargers[high.id].wants_charge
                    and snapshot.chargers[low.id].wants_charge
                ):
                    continue
                assert (
                    allocation.current_of(high.id)
                    >= allocation.current_of(low.id) - TOLERANCE
                ), (
                    f"{high.id} (prioridade {high.priority}) recebeu "
                    f"{allocation.current_of(high.id):.3f} A, menos que "
                    f"{low.id} (prioridade {low.priority}) com "
                    f"{allocation.current_of(low.id):.3f} A"
                )


# ---------------------------------------------------------------------------
# I5 — determinismo: mesma entrada, mesma saída
# ---------------------------------------------------------------------------


@given(installations())
@HYPOTHESIS_SETTINGS
def test_i5_deterministic(installation: tuple[Topology, WorldSnapshot]) -> None:
    topology, snapshot = installation
    first = compute_setpoints(topology, snapshot)
    second = compute_setpoints(topology, snapshot)

    for charger in topology.chargers():
        a = first.setpoints[charger.id]
        b = second.setpoints[charger.id]
        assert a.current_a == b.current_a
        assert a.source == b.source


# ---------------------------------------------------------------------------
# I6 — reduções nunca são adiadas por banda morta, rampa ou dwell
# (segurança: descer corrente é proteção, não otimização)
# ---------------------------------------------------------------------------


@given(installations(), st.floats(0.0, 64.0, allow_nan=False))
@HYPOTHESIS_SETTINGS
def test_i6_reductions_are_never_deferred(
    installation: tuple[Topology, WorldSnapshot], previous_level: float
) -> None:
    topology, snapshot = installation
    undamped = compute_setpoints(topology, snapshot, config=DampingConfig())

    previous = {charger.id: previous_level for charger in topology.chargers()}
    damped = compute_setpoints(
        topology,
        snapshot,
        previous_a=previous,
        config=DampingConfig(deadband_a=5.0, ramp_up_a_per_s=0.1, resume_dwell_s=600.0),
        dt_s=1.0,
    )

    for charger in topology.chargers():
        target = undamped.current_of(charger.id)
        applied = damped.current_of(charger.id)
        if target < previous_level:
            assert applied <= target + TOLERANCE, (
                f"{charger.id}: redução para {target:.3f} A foi adiada — "
                f"comandou {applied:.3f} A"
            )
        # Propriedade que sustenta a segurança do amortecimento: o valor
        # amortecido nunca ultrapassa o calculado, então nunca viola I1.
        assert applied <= target + TOLERANCE


# ---------------------------------------------------------------------------
# I7 — medição obsoleta degrada para o limite estático, nunca para "sem limite"
# ---------------------------------------------------------------------------


@given(installations())
@HYPOTHESIS_SETTINGS
def test_i7_stale_measurement_falls_back_to_static_limit(
    installation: tuple[Topology, WorldSnapshot],
) -> None:
    topology, snapshot = installation

    # Envelhece todas as leituras muito além do timeout.
    stale = WorldSnapshot(
        now_s=snapshot.now_s + 10_000.0,
        meters=snapshot.meters,
        chargers=snapshot.chargers,
    )
    allocation = compute_setpoints(topology, stale)

    for node in topology.nodes():
        for phase, limit in node.limits_a.items():
            allocated = sum(
                allocation.current_of(charger.id)
                for charger in node.chargers_below()
                if phase in charger.phases
            )
            ceiling = max(0.0, limit - node.reserve_a)
            assert allocated <= ceiling + TOLERANCE, (
                f"com medição obsoleta, nó {node.id} fase {phase.value} recebeu "
                f"{allocated:.3f} A contra teto estático de {ceiling:.3f} A"
            )
        if node.measurement is not None:
            assert not allocation.nodes[node.id].measurement_valid


# ---------------------------------------------------------------------------
# I8 — o resultado é finito e utilizável (nada de NaN escapando)
# ---------------------------------------------------------------------------


@given(installations())
@HYPOTHESIS_SETTINGS
def test_i8_outputs_are_finite(installation: tuple[Topology, WorldSnapshot]) -> None:
    topology, snapshot = installation
    allocation = compute_setpoints(topology, snapshot)

    for charger in topology.chargers():
        assert math.isfinite(allocation.current_of(charger.id))
    for node in topology.nodes():
        for value in allocation.nodes[node.id].headroom_a.values():
            assert math.isfinite(value)
            assert value >= 0.0
