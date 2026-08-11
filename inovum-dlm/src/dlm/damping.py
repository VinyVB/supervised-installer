"""Amortecimento do laço: banda morta, rampa e dwell time.

Sem amortecimento o laço oscila e desgasta contatores. Com amortecimento
simétrico, ele fica inseguro.

⚠️ A regra que sustenta a segurança do sistema está aqui: **toda redução é
aplicada imediatamente; apenas aumentos são amortecidos.** Disso decorre que a
corrente amortecida é sempre menor ou igual à corrente calculada pelo alocador,
elemento a elemento — e portanto o amortecimento nunca pode violar uma restrição
que o alocador respeitou. Qualquer "simplificação" que trate subida e descida do
mesmo jeito quebra essa propriedade e introduz risco físico.
"""

from __future__ import annotations

from typing import Mapping

from .domain import ChargePoint, DampingConfig, LimitSource, WorldSnapshot

__all__ = ["apply_damping"]

_EPS = 1e-9


def apply_damping(
    computed_a: Mapping[str, float],
    previous_a: Mapping[str, float],
    chargers: Mapping[str, ChargePoint],
    snapshot: WorldSnapshot,
    config: DampingConfig,
    dt_s: float,
) -> dict[str, tuple[float, LimitSource | None]]:
    """Suaviza a transição da alocação anterior para a calculada.

    Devolve, por carregador, a corrente a comandar e — quando o amortecimento
    alterou o valor — o motivo, para o registro de diagnóstico.
    """
    result: dict[str, tuple[float, LimitSource | None]] = {}

    for charger_id in sorted(computed_a):
        charger = chargers[charger_id]
        target = computed_a[charger_id]
        previous = previous_a.get(charger_id, 0.0)

        # Redução (ou nenhuma mudança): imediata, sem exceção.
        if target <= previous + _EPS:
            result[charger_id] = (target, None)
            continue

        actively_charging = previous >= charger.min_a - _EPS

        if not actively_charging:
            # Retomada a partir de suspensão. Respeita o dwell time e, quando
            # libera, salta direto para o alvo: subir em rampa a partir de zero
            # passaria pela faixa proibida entre 0 e min_a.
            state = snapshot.chargers.get(charger_id)
            suspended_since = state.suspended_since_s if state is not None else None
            if (
                suspended_since is not None
                and snapshot.now_s - suspended_since < config.resume_dwell_s
            ):
                result[charger_id] = (0.0, LimitSource.DWELL_HOLD)
            else:
                result[charger_id] = (target, None)
            continue

        # Aumento a partir de recarga já em curso.
        if target - previous < config.deadband_a:
            result[charger_id] = (previous, LimitSource.DEADBAND)
            continue

        ramped = previous + config.ramp_up_a_per_s * dt_s
        if ramped < target:
            result[charger_id] = (ramped, LimitSource.RAMP)
        else:
            result[charger_id] = (target, None)

    return result
