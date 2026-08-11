"""Núcleo de gerenciamento dinâmico de carga (DLM) — Inovum.

O pacote está dividido de forma que a lógica de decisão fique isolada de tudo
que faz I/O:

* `domain`    — tipos imutáveis: topologia, snapshot, alocação.
* `headroom`  — quanta corrente sobra em cada nó, depois da carga não-recarga.
* `allocator` — como distribuir essa margem (water-filling com prioridades).
* `damping`   — banda morta, rampa e dwell time.
* `engine`    — `compute_setpoints`, a função pura que amarra tudo.

Protocolos (OCPP, Modbus), persistência e interface ficam fora deste pacote e
dependem dele, nunca o contrário.
"""

from .domain import (
    PHASES,
    Allocation,
    ChargePoint,
    ChargerSetpoint,
    ChargerState,
    DampingConfig,
    DerivedFromChildren,
    DirectMeter,
    LimitSource,
    MeterReading,
    Node,
    NodeDiagnostics,
    Phase,
    Topology,
    WorldSnapshot,
)
from .engine import compute_setpoints

__all__ = [
    "PHASES",
    "Allocation",
    "ChargePoint",
    "ChargerSetpoint",
    "ChargerState",
    "DampingConfig",
    "DerivedFromChildren",
    "DirectMeter",
    "LimitSource",
    "MeterReading",
    "Node",
    "NodeDiagnostics",
    "Phase",
    "Topology",
    "WorldSnapshot",
    "compute_setpoints",
]
