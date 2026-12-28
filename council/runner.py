import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import aclosing

from council.ledger import Ledger
from council.types import INSIDE, Connector, ConnectorError, Message, Reply, Retrying

RETRY_WAITS = (3.0, 10.0)
log = logging.getLogger("council")


async def run(
    connector: Connector,
    messages: list[Message],
    model: str,
    ledger: Ledger,
    timeout: float = 300,
    waits: tuple[float, ...] = RETRY_WAITS,
) -> AsyncIterator[str | Reply | Retrying]:
    for attempt in range(len(waits) + 1):
        try:
            async with asyncio.timeout(timeout) as limit:
                async with aclosing(connector.stream(messages, model)) as stream:
                    async for item in stream:
                        if isinstance(item, Reply):
                            ledger.record(item)
                            yield item
                            return
                        yield item
                        limit.reschedule(asyncio.get_running_loop().time() + timeout)
            raise ConnectorError("temporary", "The model stopped without an answer.")
        except TimeoutError as exc:
            ledger.record_failure(connector.provider, model, "timeout")
            raise ConnectorError("timeout", f"Nothing arrived for {timeout:g} seconds, so Mantrana stopped waiting.") from exc
        except ConnectorError as exc:
            ledger.record_failure(connector.provider, model, exc.kind)
            if exc.kind != "temporary" or attempt == len(waits):
                raise
            yield Retrying(str(exc), waits[attempt])
        except Exception as exc:
            log.exception("%s failed", connector.provider)
            ledger.record_failure(connector.provider, model, "other")
            raise ConnectorError("other", INSIDE) from exc
        await asyncio.sleep(waits[attempt])


async def ask_one(
    connector: Connector,
    prompt: str,
    model: str,
    ledger: Ledger,
    timeout: float = 300,
    waits: tuple[float, ...] = RETRY_WAITS,
) -> Reply | ConnectorError:
    try:
        async with aclosing(run(connector, [Message("user", prompt)], model, ledger, timeout, waits)) as items:
            async for item in items:
                if isinstance(item, Reply):
                    return item
                if isinstance(item, Retrying):
                    print(f"[{connector.provider}: {item.reason} Trying again in {item.wait:g} seconds.]", flush=True)
    except ConnectorError as exc:
        return exc
    raise AssertionError("unreachable")
