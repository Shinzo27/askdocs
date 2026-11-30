"""Windows asyncio compatibility, imported before any event loop is created.

Python on Windows defaults to `ProactorEventLoop`, which psycopg's async path
refuses outright:

    InterfaceError: Psycopg cannot use the 'ProactorEventLoop' to run in async
    mode. Please use a compatible event loop ...

asyncpg has the same requirement in practice. Both drivers are happy with a
selector loop, and nothing in this codebase needs Proactor's subprocess support,
so the policy is switched once at package import — which happens before
`asyncio.run(...)` in alembic's env.py and before uvicorn builds its loop.

Importing this module on Linux or macOS is a no-op.
"""

from __future__ import annotations

import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
