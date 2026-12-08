"""Pipeline: o roteiro de cada execução.

Para cada loja: extrai (coletor) -> transforma (classifica e filtra) -> carrega
(banco) -> alerta (Telegram). Cada loja roda isolada: se uma falhar, o erro fica
registrado na tabela runs e as outras seguem normalmente. No fim de cada loja,
com ou sem falha, as respostas que ela baixou vão para a camada bruta.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime

from monitor_ps5.alerts.rules import should_alert
from monitor_ps5.alerts.telegram import TelegramBot, TelegramError, format_alert
from monitor_ps5.collectors.base import Collector
from monitor_ps5.http_client import BlockedError, DisallowedByRobotsError
from monitor_ps5.models import Offer, RunStatus
from monitor_ps5.storage.raw import RawArchive
from monitor_ps5.storage.repository import Repository
from monitor_ps5.transform.classifier import classify

logger = logging.getLogger(__name__)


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
    ) -> None:
        """Em dry-run, a coleta e o histórico funcionam normalmente, mas os alertas
        só aparecem no log: não são enviados nem registrados como enviados.

        `raw_archive` deve ser o mesmo entregue ao HttpClient dos coletores.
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
            text = format_alert(offer, self._price_limit_cents)
            log_fields = {"store": store, "offer_key": offer.offer_key}
            if self._dry_run or self._bot is None:
                logger.info("alerta (dry-run, não enviado)", extra=log_fields | {"text": text})
                alerts += 1
                continue
            try:
                self._bot.send_message(text)
            except TelegramError as exc:
                # Não registra: na próxima execução a oferta conta como não alertada
                # e o envio é tentado de novo.
                logger.error("falha ao enviar alerta", extra=log_fields | {"error": str(exc)})
                continue
            # Só registra depois que o envio deu certo.
            self._repo.record_alert(run_id, offer, self._price_limit_cents, self._clock())
            logger.info("alerta enviado", extra=log_fields)
            alerts += 1
        return alerts
