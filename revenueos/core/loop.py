"""The event loop of the web server. On Windows, Python stops listening for ever when one visitor drops the connection while it is being accepted (WinError 64),
and its other loop stops at 512 connections. This one waits for the next visitor instead."""
import asyncio, sys

NAME = "auto"

if sys.platform == "win32":
    NAME = "revenueos.core.loop:steady"

    class _Accepting(asyncio.IocpProactor):
        def accept(self, listener):
            take = super().accept

            async def next_one():
                while True:
                    try:
                        return await take(listener)
                    except OSError:
                        if listener.fileno() == -1:  # the server itself was stopped
                            raise
                        await asyncio.sleep(0.01)
            return asyncio.ensure_future(next_one(), loop=self._loop)

    class _Loop(asyncio.ProactorEventLoop):
        def call_exception_handler(self, context):
            if isinstance(context.get("exception"), OSError) and "accept_coro" in repr(context.get("future")):
                return  # the visitor who left; the next one is already awaited
            super().call_exception_handler(context)

    def steady():
        return _Loop(_Accepting())
