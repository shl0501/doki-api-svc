"""Real loopback TCP pressure, separate from the blocked-ASGI-send unit tests.

This checks the API relay's transport boundary, not real Chat persistence or
multi-process service qualification (those belong to the cross-service harness).
"""
import asyncio
import socket

from app.services.chat_stream.relay_observer import RelayBudget, RelayLimits, RelayObserver


async def test_nonreading_tcp_client_exercises_drain_and_detaches():
    loop = asyncio.get_running_loop()
    finished = loop.create_future()
    budget = RelayBudget(8_388_608)
    max_buffer = 0
    max_drain = 0.0

    async def connected(reader, writer):
        nonlocal max_buffer, max_drain
        writer.get_extra_info('socket').setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        writer.transport.set_write_buffer_limits(high=4096, low=1024)
        observer = RelayObserver(RelayLimits(
            max_frames=1024, max_bytes=8_388_608,
            send_timeout_seconds=0.05,
        ), budget)

        async def source():
            for _ in range(4096):
                yield b'x' * 16_384
                await asyncio.sleep(0.001)

        async def send(data):
            nonlocal max_buffer, max_drain
            writer.write(data)
            max_buffer = max(max_buffer, writer.transport.get_write_buffer_size())
            started = loop.time()
            try:
                await writer.drain()
            finally:
                max_drain = max(max_drain, loop.time() - started)

        try:
            reason = await observer.run(source(), send)
            finished.set_result(reason)
        except BaseException as exc:
            if not finished.done():
                finished.set_exception(exc)
        finally:
            writer.transport.abort()

    server = await asyncio.start_server(connected, '127.0.0.1', 0)
    client = socket.socket()
    client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
    client.setblocking(False)
    try:
        await loop.sock_connect(client, server.sockets[0].getsockname())
        # Deliberately never read: do not let StreamReader prefetch hide pressure.
        assert await asyncio.wait_for(finished, 10) == 'send_timeout'
        assert max_buffer > 4096
        assert max_drain >= 0.04
        assert budget.retained_bytes == 0
    finally:
        client.close()
        server.close()
        await server.wait_closed()
