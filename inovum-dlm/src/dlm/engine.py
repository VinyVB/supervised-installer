"""Núcleo do DLM: a função pura que decide as correntes.

Esta é a fronteira mais importante da arquitetura. `compute_setpoints` não faz
I/O: recebe a configuração da instalação, uma fotografia do instante e a decisão
anterior, e devolve os setpoints. Nada de rede, banco ou relógio — o tempo entra
como parâmetro.

A razão é testabilidade. Toda a lógica que decide corrente elétrica vive aqui e
pode ser exercitada aos milhares de cenários por segundo, sem hardware. O que é
difícil de testar (protocolos, dispositivos, tempo real) fica fora e é
deliberadamente burro.
"""

from __future__ import annotations

from typing import Mapping

from .allocator import allocate
from .damping import apply_damping
from .domain import (
    Allocation,
    ChargerSetpoint,
    DampingConfig,
    LimitSource,
    NodeDiagnostics,
    Topology,
    WorldSnapshot,
)
from .headroom import compute_headroom, constraints_for

__all__ = ["compute_setpoints"]


def compute_setpoints(
    topology: Topology,
    snapshot: WorldSnapshot,
    previous_a: Mapping[str, float] | None = None,
    config: DampingConfig | None = None,
    dt_s: float = 1.0,
) -> Allocation:
    """Decide a corrente de cada carregador para este instante.

    Args:
        topology: a instalação — limites, hierarquia e vínculo com medidores.
            Vem da configuração, informada pelo responsável técnico.
        snapshot: medições e estado dos carregadores neste instante.
        previous_a: setpoints do ciclo anterior, para banda morta e rampa.
        config: parâmetros de amortecimento e de obsolescência de medição.
        dt_s: tempo decorrido desde o ciclo anterior, em segundos.
    """
    config = config or DampingConfig()
    previous_a = previous_a or {}

    headroom = compute_headroom(topology, snapshot, config.staleness_timeout_s)
    constraints = constraints_for(topology, headroom)

    chargers = {charger.id: charger for charger in topology.chargers()}
    result = allocate(chargers.values(), constraints, snapshot)

    damped = apply_damping(
        computed_a=result.currents_a,
        previous_a=previous_a,
        chargers=chargers,
        snapshot=snapshot,
        config=config,
        dt_s=dt_s,
    )

    # Um nó cego (medição ausente ou obsoleta) não invalida a alocação — ela já
    # foi calculada sobre o limite estático —, mas precisa aparecer no
    # diagnóstico do carregador afetado, porque muda a natureza da garantia que
    # o sistema oferece ali. Só interessa aos carregadores *abaixo* do nó cego.
    degraded_above: dict[str, list[str]] = {}
    for node in topology.nodes():
        if headroom[node.id].measurement_valid or node.measurement is None:
            continue
        for charger in node.chargers_below():
            degraded_above.setdefault(charger.id, []).append(node.id)

    setpoints: dict[str, ChargerSetpoint] = {}
    for charger_id, (current_a, damping_source) in damped.items():
        binding = result.bindings.get(charger_id)
        source = damping_source or (
            binding.source if binding is not None else LimitSource.NODE_PHASE
        )
        detail = "" if damping_source is not None else (binding.detail if binding else "")

        blind = degraded_above.get(charger_id)
        if blind is not None and source is LimitSource.NODE_PHASE:
            source = LimitSource.FALLBACK_STALE
            detail = f"{detail} (sem medição em: {', '.join(sorted(blind))})".strip()

        setpoints[charger_id] = ChargerSetpoint(
            charger_id=charger_id,
            current_a=current_a,
            source=source,
            detail=detail,
        )

    nodes = {
        node_id: NodeDiagnostics(
            node_id=node_id,
            headroom_a=dict(node.available_a),
            other_load_a=dict(node.other_load_a),
            measurement_valid=node.measurement_valid,
        )
        for node_id, node in headroom.items()
    }

    return Allocation(setpoints=setpoints, nodes=nodes)
