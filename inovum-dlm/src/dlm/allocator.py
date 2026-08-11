"""Alocação de corrente entre carregadores: water-filling com prioridades.

O problema é acoplado — carregadores em fases diferentes disputam restrições
diferentes — então não existe uma divisão proporcional única que respeite todas
as fases ao mesmo tempo. O water-filling converge para uma alocação *max-min
justa*: eleva todos igualmente até uma restrição travar, congela quem ela
prende, e segue com os demais.

Sobre a corrente mínima: a IEC 61851 não admite recarga abaixo de 6 A, o que
introduz um componente discreto no problema — com margem para 2,5 carregadores,
um precisa parar. A escolha de quem para é feita por `_pick_victim`, e é onde
mora a política de justiça.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from .domain import ChargePoint, LimitSource, Phase, WorldSnapshot

__all__ = ["AllocationResult", "allocate"]

_EPS = 1e-9

Constraint = tuple[str, Phase, float, frozenset[str]]


@dataclass(frozen=True)
class _Binding:
    """Por que um carregador parou de subir."""

    source: LimitSource
    detail: str = ""


@dataclass(frozen=True)
class AllocationResult:
    currents_a: Mapping[str, float]
    bindings: Mapping[str, _Binding]


def _water_fill(
    group: Sequence[ChargePoint],
    fixed: Mapping[str, float],
    constraints: Sequence[Constraint],
) -> tuple[dict[str, float], dict[str, _Binding]]:
    """Eleva igualmente as correntes de `group` até travar.

    `fixed` são alocações já decididas (classes de prioridade superiores), que
    consomem margem mas não sobem mais.
    """
    by_id = {charger.id: charger for charger in group}
    alloc: dict[str, float] = {charger.id: 0.0 for charger in group}
    bindings: dict[str, _Binding] = {}
    unsaturated: set[str] = set(alloc)

    def used(subject: frozenset[str]) -> float:
        # `sorted` não é cosmético: a soma de ponto flutuante depende da ordem,
        # e a ordem de iteração de um frozenset de strings varia com o hash seed
        # do processo. Sem isto, o invariante de determinismo falharia entre
        # execuções distintas.
        return sum(
            fixed.get(cid, 0.0) + alloc.get(cid, 0.0) for cid in sorted(subject)
        )

    while unsaturated:
        # Maior incremento igual que ainda cabe em todas as restrições.
        deltas: list[float] = [
            by_id[cid].max_a - alloc[cid] for cid in unsaturated
        ]
        for _node_id, _phase, available, subject in constraints:
            sharing = len(unsaturated & subject)
            if sharing:
                deltas.append((available - used(subject)) / sharing)

        delta = max(0.0, min(deltas))
        if delta > _EPS:
            for cid in unsaturated:
                alloc[cid] += delta

        # Quem travou: pelo próprio máximo, ou por uma restrição que fechou.
        saturated: set[str] = set()
        for cid in sorted(unsaturated):
            if alloc[cid] >= by_id[cid].max_a - _EPS:
                bindings[cid] = _Binding(LimitSource.CHARGER_MAX)
                saturated.add(cid)

        for node_id, phase, available, subject in constraints:
            if used(subject) < available - _EPS:
                continue
            for cid in sorted(unsaturated & subject):
                if cid not in saturated:
                    bindings[cid] = _Binding(
                        LimitSource.NODE_PHASE,
                        f"nó {node_id}, fase {phase.value}",
                    )
                    saturated.add(cid)

        if not saturated:
            # Nenhum progresso possível e nada travou explicitamente: encerra
            # para garantir terminação. Não deveria ocorrer com restrições
            # bem-formadas, mas um laço infinito aqui pararia o controle.
            for cid in sorted(unsaturated):
                bindings.setdefault(cid, _Binding(LimitSource.NODE_PHASE, "sem margem"))
            break

        unsaturated -= saturated

    return alloc, bindings


def _allocate_by_priority(
    candidates: Sequence[ChargePoint],
    constraints: Sequence[Constraint],
) -> tuple[dict[str, float], dict[str, _Binding]]:
    """Atende classes de prioridade em ordem decrescente.

    Uma classe superior é levada ao máximo antes de a seguinte receber qualquer
    corrente — é o significado de prioridade, e implica que uma classe alta pode
    legitimamente zerar as de baixo.
    """
    currents: dict[str, float] = {}
    bindings: dict[str, _Binding] = {}

    priorities = sorted({charger.priority for charger in candidates}, reverse=True)
    for priority in priorities:
        group = [c for c in candidates if c.priority == priority]
        group_alloc, group_bindings = _water_fill(group, currents, constraints)
        currents.update(group_alloc)
        bindings.update(group_bindings)

    return currents, bindings


def _pick_victim(
    violators: Sequence[ChargePoint], snapshot: WorldSnapshot
) -> ChargePoint:
    """Escolhe quem cede a vez quando não há margem para todos.

    Critério, nesta ordem: menor prioridade primeiro; entre iguais, quem já
    recebeu mais energia na janela corrente cede (é o mecanismo de rodízio); id
    como desempate, para que a decisão seja determinística.
    """

    def key(charger: ChargePoint) -> tuple[int, float, str]:
        state = snapshot.chargers.get(charger.id)
        energy = state.energy_wh_window if state is not None else 0.0
        return (charger.priority, -energy, charger.id)

    return min(violators, key=key)


def allocate(
    chargers: Iterable[ChargePoint],
    constraints: Sequence[Constraint],
    snapshot: WorldSnapshot,
) -> AllocationResult:
    """Distribui a margem disponível entre os carregadores que pedem recarga.

    Garantias (verificadas em `tests/test_invariants.py`):

    * nenhuma restrição é excedida;
    * cada corrente é 0 ou está em ``[min_a, max_a]`` — nunca na faixa proibida;
    * a saída é determinística para a mesma entrada.
    """
    currents: dict[str, float] = {}
    bindings: dict[str, _Binding] = {}

    candidates: list[ChargePoint] = []
    for charger in sorted(chargers, key=lambda c: c.id):
        state = snapshot.chargers.get(charger.id)
        if state is None or not state.wants_charge:
            currents[charger.id] = 0.0
            bindings[charger.id] = _Binding(LimitSource.NOT_CHARGING)
        else:
            candidates.append(charger)

    # Retira um candidato por vez até que todos os remanescentes alcancem a
    # corrente mínima. Cada iteração remove exatamente um, então termina.
    while True:
        active_alloc, active_bindings = _allocate_by_priority(candidates, constraints)
        violators = [c for c in candidates if active_alloc[c.id] < c.min_a - _EPS]
        if not violators:
            currents.update(active_alloc)
            bindings.update(active_bindings)
            break

        victim = _pick_victim(violators, snapshot)
        candidates.remove(victim)
        currents[victim.id] = 0.0
        bindings[victim.id] = _Binding(
            LimitSource.SUSPENDED_ROTATION
            if len(violators) > 1
            else LimitSource.SUSPENDED_INSUFFICIENT,
            f"margem insuficiente para {victim.min_a:g} A",
        )

    return AllocationResult(currents_a=currents, bindings=bindings)
