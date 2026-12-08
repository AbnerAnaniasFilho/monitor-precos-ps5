"""Pipeline: o roteiro de cada execução.

Para cada loja: extrai (coletor) -> transforma (classifica e filtra) -> carrega
(banco) -> alerta (Telegram: preço no limite e modelo que voltou ao estoque).
Cada loja roda isolada: se uma falhar, o erro fica registrado na tabela runs e
as outras seguem normalmente. No fim de cada loja, com ou sem falha, as
respostas que ela baixou vão para a camada bruta.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from monitor_ps5.alerts.rules import should_alert, should_alert_restock
from monitor_ps5.alerts.telegram import (
    TelegramBot,
    TelegramError,
    format_alert,
    format_restock_alert,
)
from monitor_ps5.collectors.base import Collector
from monitor_ps5.http_client import BlockedError, DisallowedByRobotsError
from monitor_ps5.models import ConsoleModel, Offer, RunStatus
from monitor_ps5.storage.raw import RawArchive
from monitor_ps5.storage.repository import Repository
from monitor_ps5.transform.classifier import classify

logger = logging.getLogger(__name__)

# Quantas coletas anteriores a regra de volta ao estoque olha. Ela só precisa
# achar a falta mais recente; 100 coletas são uns 4 dias de hora em hora.
RESTOCK_HISTORY_RUNS = 100


def utc_now() -> datetime:
    return datetime.now(UTC)


def transform_offers(offers: Sequence[Offer], min_sane_price_cents: int) -> list[Offer]:
    """Transformação: classifica cada oferta e fica só com consoles PS5 novos.

    Descarta o que o classificador rejeita, preços baixos demais para um console
    (quase sempre acessório ou jogo) e ofertas repetidas na mesma coleta.
    """
    kept: dict[str, Offer] = {}
    for offer in offers:
        result = classify(offer.title)
        if not result.accepted:
            reason = str(result.rejection)
        elif offer.cash_price_cents < min_sane_price_cents:
            reason = "preco_baixo_demais"
        elif offer.offer_key in kept:
            reason = "repetida"
        else:
            kept[offer.offer_key] = replace(offer, model=result.model)
            continue
        logger.debug("oferta descartada", extra={"reason": reason, "title": offer.title})
    return list(kept.values())


class Pipeline:
    def __init__(
        self,
        repo: Repository,
        bot: TelegramBot | None,
        price_limit_cents: int,
        min_sane_price_cents: int,
        dry_run: bool = False,
        clock: Callable[[], datetime] = utc_now,
        raw_archive: RawArchive | None = None,
        restock_min_missed_runs: int | None = None,
    ) -> None:
        """Em dry-run, a coleta e o histórico funcionam normalmente, mas os alertas
        só aparecem no log: não são enviados nem registrados como enviados.

        `raw_archive` deve ser o mesmo entregue ao HttpClient dos coletores.
        `restock_min_missed_runs` liga o aviso de volta ao estoque (None = desligado).
        `clock` devolve "agora"; os testes trocam por um relógio controlado.
        """
        if bot is None and not dry_run:
            raise ValueError("sem bot do Telegram, só dá para rodar em dry-run")
        self._repo = repo
        self._bot = bot
        self._price_limit_cents = price_limit_cents
        self._min_sane_price_cents = min_sane_price_cents
        self._dry_run = dry_run
        self._clock = clock
        self._raw_archive = raw_archive
        self._restock_min_missed_runs = restock_min_missed_runs

    def run(self, collectors: Sequence[Collector]) -> dict[str, RunStatus]:
        """Roda todas as lojas e devolve como terminou cada uma: {loja: status}."""
        return {collector.name: self._run_store(collector) for collector in collectors}

    def _run_store(self, collector: Collector) -> RunStatus:
        store = collector.name
        run_id = self._repo.start_run(store, self._clock())
        offers_count = error = None
        try:
            collected = collector.collect()
            offers = transform_offers(collected, self._min_sane_price_cents)
            self._repo.save_offers(run_id, offers)
            alerts = self._send_alerts(run_id, store, offers)
            restock_alerts = self._send_restock_alerts(run_id, store, offers)
        except (BlockedError, DisallowedByRobotsError) as exc:
            status, error = RunStatus.BLOCKED, str(exc)
            logger.warning("loja bloqueou a coleta", extra={"store": store, "error": error})
        except Exception as exc:  # a falha de uma loja não pode derrubar as outras
            status, error = RunStatus.ERROR, repr(exc)
            logger.exception("coleta falhou", extra={"store": store})
        else:
            status, offers_count = RunStatus.OK, len(offers)
            logger.info(
                "coleta concluída",
                extra={
                    "store": store,
                    "collected": len(collected),
                    "accepted": offers_count,
                    "alerts": alerts,
                    "restock_alerts": restock_alerts,
                },
            )
        self._save_raw(run_id, store)
        self._repo.finish_run(run_id, status, self._clock(), offers_count, error)
        return status

    def _save_raw(self, run_id: int, store: str) -> None:
        """Grava as respostas que a loja baixou, inclusive as de uma coleta que falhou."""
        if self._raw_archive is None:
            return
        try:
            files = self._raw_archive.flush(store, run_id)
            self._repo.save_raw_responses(run_id, store, files)
        except Exception:  # a camada bruta é um extra: nunca derruba a coleta
            logger.exception("falha ao guardar as respostas brutas", extra={"store": store})
            return
        logger.debug("respostas brutas guardadas", extra={"store": store, "files": len(files)})

    def _send_alerts(self, run_id: int, store: str, offers: Sequence[Offer]) -> int:
        """Aplica a regra de alerta a cada oferta e devolve quantos alertas saíram
        (em dry-run, quantos teriam saído)."""
        previous_run = self._repo.previous_successful_run_id(store, before_run_id=run_id)
        previous_totals = self._repo.installment_totals_in_run(previous_run) if previous_run else {}
        last_alerts = self._repo.last_alerted_totals()

        alerts = 0
        for offer in offers:
            if not should_alert(
                current_total=offer.installment_total_cents,
                price_limit=self._price_limit_cents,
                last_alerted_total=last_alerts.get(offer.offer_key),
                previous_total=previous_totals.get(offer.offer_key),
            ):
                continue
            if self._deliver(
                format_alert(offer, self._price_limit_cents),
                {"kind": "price", "store": store, "offer_key": offer.offer_key},
                record=lambda offer=offer: self._repo.record_alert(
                    run_id, offer, self._price_limit_cents, self._clock()
                ),
            ):
                alerts += 1
        return alerts

    def _send_restock_alerts(self, run_id: int, store: str, offers: Sequence[Offer]) -> int:
        """Avisa os modelos que voltaram ao estoque nesta loja e devolve quantos avisos
        saíram (em dry-run, quantos teriam saído). A unidade é o modelo, não a
        oferta; o aviso mostra a oferta mais barata dele."""
        if self._restock_min_missed_runs is None or not offers:
            return 0
        history = self._repo.models_in_previous_runs(
            store, before_run_id=run_id, limit=RESTOCK_HISTORY_RUNS
        )
        last_alerts = self._repo.last_restock_alert_run_ids(store)

        alerts = 0
        for model, offer in cheapest_by_model(offers).items():
            if not should_alert_restock(
                history=[(past_run, model in models) for past_run, models in history],
                last_alert_run_id=last_alerts.get(model),
                min_missed_runs=self._restock_min_missed_runs,
            ):
                continue
            seen_before = self._repo.model_seen_before(store, model, before_run_id=run_id)
            if self._deliver(
                format_restock_alert(offer, self._price_limit_cents, seen_before=seen_before),
                {"kind": "restock", "store": store, "model": model, "offer_key": offer.offer_key},
                record=lambda offer=offer: self._repo.record_restock_alert(
                    run_id, offer, self._clock()
                ),
            ):
                alerts += 1
        return alerts

    def _deliver(self, text: str, log_fields: dict[str, Any], record: Callable[[], None]) -> bool:
        """Envia um aviso e, só se o envio der certo, chama `record` para registrá-lo.

        Devolve se o aviso conta como enviado. Em dry-run, ele só vai para o log
        (conta, mas não é registrado). Se o Telegram falhar, nada é registrado e
        a próxima execução tenta de novo.
        """
        if self._dry_run or self._bot is None:
            logger.info("alerta (dry-run, não enviado)", extra=log_fields | {"text": text})
            return True
        try:
            self._bot.send_message(text)
        except TelegramError as exc:
            logger.error("falha ao enviar alerta", extra=log_fields | {"error": str(exc)})
            return False
        record()
        logger.info("alerta enviado", extra=log_fields)
        return True


def cheapest_by_model(offers: Sequence[Offer]) -> dict[ConsoleModel, Offer]:
    """A oferta mais barata de cada modelo: pelo total no cartão ou, sem ele, pelo preço à vista."""
    cheapest: dict[ConsoleModel, Offer] = {}
    for offer in offers:
        if offer.model is None:
            continue
        current = cheapest.get(offer.model)
        if current is None or _comparable_price(offer) < _comparable_price(current):
            cheapest[offer.model] = offer
    return cheapest


def _comparable_price(offer: Offer) -> int:
    if offer.installment_total_cents is not None:
        return offer.installment_total_cents
    return offer.cash_price_cents
