"""Cálculo da margem (headroom) disponível para recarga em cada nó.

Este é o passo que torna o gerenciamento *dinâmico*: a corrente disponível para
os carregadores é o que sobra do limite depois da carga que não é de recarga.

    carga_não_recarga[fase] = medição[fase] − Σ corrente medida dos carregadores abaixo
    margem[fase]            = limite[fase] − carga_não_recarga[fase] − reserva

Quando a medição de um nó não é confiável (ausente ou obsoleta), o nó degrada
para o limite estático descontado da carga presumida — nunca para "sem limite".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .domain import (
    PHASES,
    ChargePoint,
    DerivedFromChildren,
    DirectMeter,
    Node,
    Phase,
    PhaseCurrents,
    Topology,
    WorldSnapshot,
)

__all__ = ["NodeHeadroom", "compute_headroom"]


@dataclass(frozen=True)
class NodeHeadroom:
    node_id: str
    available_a: dict[Phase, float]
    other_load_a: dict[Phase, float]
    measurement_valid: bool


def _charger_draw_below(node: Node, snapshot: WorldSnapshot) -> dict[Phase, float]:
    """Corrente medida dos carregadores abaixo do nó, somada por fase."""
    draw = {phase: 0.0 for phase in PHASES}
    for charger in node.chargers_below():
        state = snapshot.chargers.get(charger.id)
        if state is None:
            continue
        for phase in charger.phases:
            draw[phase] += state.measured_a
    return draw


def _measured_load(
    node: Node, snapshot: WorldSnapshot, staleness_timeout_s: float
) -> dict[Phase, float] | None:
    """Carga total no nó, ou ``None`` se a medição não for confiável.

    ``None`` é uma resposta legítima e frequente — perda de medidor é o modo de
    falha mais comum em campo. Quem chama precisa tratá-la, e trata degradando
    para o limite estático.
    """
    measurement = node.measurement

    if measurement is None:
        return None

    if isinstance(measurement, DirectMeter):
        reading = snapshot.meters.get(measurement.meter_id)
        if reading is None:
            return None
        if snapshot.now_s - reading.timestamp_s > staleness_timeout_s:
            return None
        return {phase: reading.currents_a.get(phase, 0.0) for phase in PHASES}

    if isinstance(measurement, DerivedFromChildren):
        # ⚠️ Direção segura: se QUALQUER parcela faltar, a soma fica subestimada
        # e a margem aparente maior que a real. Uma derivação incompleta é
        # inválida, não parcial.
        total = {phase: 0.0 for phase in PHASES}
        for child in node.children:
            child_load = _measured_load(child, snapshot, staleness_timeout_s)
            if child_load is None:
                return None
            for phase in PHASES:
                total[phase] += child_load[phase]
        return total

    raise AssertionError(f"tipo de medição não tratado: {measurement!r}")


def compute_headroom(
    topology: Topology,
    snapshot: WorldSnapshot,
    staleness_timeout_s: float,
) -> dict[str, NodeHeadroom]:
    """Margem disponível para recarga em cada nó, fase a fase.

    A margem é sempre não-negativa: um nó já sobrecarregado por carga alheia
    reporta zero, e cabe ao alocador não distribuir nada ali.
    """
    result: dict[str, NodeHeadroom] = {}

    for node in topology.nodes():
        load = _measured_load(node, snapshot, staleness_timeout_s)
        valid = load is not None

        other_load: dict[Phase, float] = {}
        if load is not None:
            charger_draw = _charger_draw_below(node, snapshot)
            for phase in PHASES:
                # Ruído de medição e defasagem temporal podem tornar a subtração
                # negativa. Zero é o piso seguro: valor negativo inflaria a
                # margem acima do próprio limite estrutural.
                other_load[phase] = max(0.0, load[phase] - charger_draw[phase])
        else:
            assumed = node.assumed_other_load_a or {}
            for phase in PHASES:
                other_load[phase] = assumed.get(phase, 0.0)

        available: dict[Phase, float] = {}
        for phase, limit in node.limits_a.items():
            available[phase] = max(0.0, limit - other_load[phase] - node.reserve_a)

        result[node.id] = NodeHeadroom(
            node_id=node.id,
            available_a=available,
            other_load_a=other_load,
            measurement_valid=valid,
        )

    return result


def constraints_for(
    topology: Topology,
    headroom: Mapping[str, NodeHeadroom],
) -> tuple[tuple[str, Phase, float, frozenset[str]], ...]:
    """Achata a árvore em restrições ``(nó, fase, margem, carregadores sujeitos)``.

    O alocador só precisa desta lista: para cada restrição, a soma das correntes
    dos carregadores listados não pode exceder a margem. A estrutura de árvore
    já foi consumida aqui.
    """
    constraints: list[tuple[str, Phase, float, frozenset[str]]] = []

    for node in topology.nodes():
        node_headroom = headroom[node.id]
        below: tuple[ChargePoint, ...] = node.chargers_below()
        for phase, available in sorted(
            node_headroom.available_a.items(), key=lambda item: item[0].value
        ):
            subject = frozenset(c.id for c in below if phase in c.phases)
            if subject:
                constraints.append((node.id, phase, available, subject))

    return tuple(constraints)
