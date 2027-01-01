"""SQLite connection factory and unit of work.

This is the ONLY place (together with the repos and migrations) allowed to
import ``sqlite3``. Every connection is configured with the three mandatory
PRAGMAs (``journal_mode=WAL``, ``foreign_keys=ON``, ``busy_timeout``) and a
``sqlite3.Row`` row factory.

The :class:`SqliteUnitOfWork` runs in the driver's autocommit mode
(``isolation_level=None``) and manages transactions EXPLICITLY via
``BEGIN``/``COMMIT``/``ROLLBACK`` so callers get deterministic boundaries.

Write scopes (the default) open with ``BEGIN IMMEDIATE``: the WAL write lock
is acquired up front, so ``busy_timeout`` applies at the single blocking point
(``BEGIN``) and a read-then-write sequence inside the transaction can never
hit ``SQLITE_BUSY_SNAPSHOT`` mid-way - the failure mode ``busy_timeout`` does
NOT cover. Read-only scopes (``write=False``) keep the deferred ``BEGIN`` so
WAL readers never queue behind writers.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
import weakref

from ....config import NexusConfig
from ....domain.ids import project_label
from ....errors import (
    ErrorCode,
    OktoNexusError,
    db_error_from_exception,
    is_retryable_db_exception,
)
from ..waiter import SleepPollWaiter
from .write_gate import WriteGate

# Retry budget for the one-time WAL conversion of a fresh database (see
# ConnectionFactory._enable_wal): attempts x sleep bounds the wait to ~1s.
_WAL_RETRY_ATTEMPTS = 20
_WAL_RETRY_SLEEP_SECONDS = 0.05


class SqliteUnitOfWork:
    """Explicit transactional scope over a single SQLite connection.

    Use as a context manager. On clean exit the transaction is committed; on
    exception it is rolled back. On exit the connection is closed, or handed
    back to its owner through ``release`` when the owner reuses connections.
    ``write=True`` (the default) opens with ``BEGIN IMMEDIATE``; ``write=False``
    opens a deferred read snapshot.
    """

    def __init__(self, connection: sqlite3.Connection, write: bool = True, before_write=None,
                 writer_gate=None, busy_timeout_ms=5000, release=None,
                 renew=None) -> None:
        self.connection = connection
        self._release = release
        self._write = write
        self._active = False
        self._before_write = before_write
        self._writer_gate = writer_gate if write else None
        self._busy_timeout_ms = busy_timeout_ms
        self._renew = renew if write else None
        self._gate_acquired = False
        self._after_commit = []

    def __enter__(self) -> "SqliteUnitOfWork":
        statement = "BEGIN IMMEDIATE" if self._write else "BEGIN"
        try:
            if self._writer_gate is not None:
                try:
                    remaining = self._writer_gate.acquire(self._busy_timeout_ms / 1000)
                except TimeoutError as exc:
                    raise OktoNexusError(ErrorCode.DB_ERROR,
                        "SQLite writer admission timed out. Retry the transaction.", {}, retryable=True) from exc
                self._gate_acquired = True
                # Settings change under this gate. A connection chosen before
                # the wait may carry the functions of the older mode (#88).
                renewed = self._renew() if self._renew is not None else None
                if renewed is not None:
                    self.connection, self._release = renewed
                self.connection.execute(f"PRAGMA busy_timeout={int(remaining * 1000)}")
            self.connection.execute(statement)
            if self._gate_acquired:
                self.connection.execute(f"PRAGMA busy_timeout={int(self._busy_timeout_ms)}")
            if self._write and self._before_write:
                self._before_write(self.connection)
        except BaseException as exc:
            # __exit__ never runs when __enter__ raises: close the connection
            # here. Lock/busy contention surfaces as a retryable DB_ERROR.
            self._close(reuse=False)
            if isinstance(exc, sqlite3.Error):
                raise db_error_from_exception("starting a transaction", exc) from exc
            raise
        self._active = True
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        reuse = False
        try:
            if exc_type is not None:
                self.rollback()
            else:
                self.commit()
                # Only a clean unit of work leaves a connection that the next
                # one may use. After a failure the connection is closed.
                reuse = not self.connection.in_transaction
        finally:
            self._close(reuse=reuse)
        # Do not suppress exceptions raised inside the with-block.
        return False

    def require_active_writer(self) -> None:
        """Require this factory's writer admission and an open transaction."""
        if not (self._active and self._write and self.connection.in_transaction):
            raise RuntimeError("An active write unit of work is required.")

    def _close(self, *, reuse):
        try:
            if self._release is not None:
                self._release(self.connection, reuse)
            else:
                self.connection.close()
        finally:
            if self._gate_acquired:
                self._gate_acquired = False
                self._writer_gate.release()

    def commit(self) -> None:
        if self._active:
            try:
                self.connection.execute("COMMIT")
            except BaseException:
                self._after_commit.clear()
                raise
            self._active = False
            callbacks, self._after_commit = self._after_commit, []
            # Keep writer admission until the committed in-memory cache is
            # applied. Another writer must not replay an older value later.
            for callback in callbacks:
                callback()

    def after_commit(self, callback) -> None:
        """Stage an infallible, nonblocking cache update, with no database I/O."""
        if not self._active or not self._write:
            raise RuntimeError("Commit callbacks require an active write transaction.")
        self._after_commit.append(callback)

    def rollback(self) -> None:
        self._after_commit.clear()
        if self._active:
            self.connection.execute("ROLLBACK")
            self._active = False


class _PooledConnection:
    """The reusable connection of one thread, with the state it was opened under."""

    __slots__ = ("conn", "key", "busy", "retire", "__weakref__")

    def __init__(self, conn: sqlite3.Connection, key: tuple) -> None:
        self.conn, self.key, self.busy, self.retire = conn, key, False, False

    def close(self) -> None:
        conn, self.conn = self.conn, None
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:  # pragma: no cover - close never matters
                pass

    def __del__(self) -> None:
        # A thread that ends drops its holder. Close the handle explicitly.
        self.close()


class ConnectionFactory:
    """Creates configured SQLite connections and units of work.

    Ensures ``home_dir`` exists (idempotently) at construction time.

    Each thread reuses ONE connection for its units of work. A fresh connection
    must parse the whole schema on its first statement, which is far more
    costly than the work of a typical unit of work. :meth:`get_connection`
    still returns a new connection that the caller owns and closes.
    """

    def __init__(self, config: NexusConfig) -> None:
        self._config = config
        self._runtime_owner = None
        self._runtime_clock = None
        # Cached probe connection for ``data_version`` (lazily opened). Guarded
        # by a lock because FastMCP may run tool calls on multiple threads.
        self._probe_conn: sqlite3.Connection | None = None
        self._probe_lock = threading.Lock()
        self._writer_gate = WriteGate()
        # Per-thread reusable connection. The registry lets close() reach the
        # connections of other threads. It holds no strong reference, so the
        # connection of a finished thread is closed with its holder.
        self._local = threading.local()
        self._pool: "weakref.WeakSet[_PooledConnection]" = weakref.WeakSet()
        self._pool_lock = threading.Lock()
        # Units of work opened, as [read, write]. The idle host logs the changes.
        self._count_lock = threading.Lock()
        self._unit_counts = [0, 0]
        self.ensure_home_dir()

    @property
    def config(self) -> NexusConfig:
        return self._config

    def ensure_home_dir(self) -> None:
        """Create the home directory if missing (idempotent)."""
        self._config.home_dir.mkdir(parents=True, exist_ok=True)

    def get_connection(self) -> sqlite3.Connection:
        """Return a NEW connection with the three mandatory PRAGMAs applied.

        The caller owns the connection and closes it.
        Raises ``DB_ERROR`` if the connection cannot be opened/configured.
        """
        return self._open_connection()

    def _open_connection(self, *, shared: bool = False) -> sqlite3.Connection:
        # ``shared`` connections may be closed by another thread (see close()).
        # Only the owner thread uses them to run statements.
        try:
            conn = sqlite3.connect(
                str(self._config.db_path),
                isolation_level=None,  # explicit transaction control
                check_same_thread=not shared,
            )
            conn.row_factory = sqlite3.Row
            # busy_timeout FIRST: on a fresh database the WAL conversion needs
            # an exclusive lock, and concurrent bootstraps would otherwise race
            # it with the driver's default timeout of 0 ("database is locked").
            conn.execute(f"PRAGMA busy_timeout={int(self._config.busy_timeout_ms)}")
            self._enable_wal(conn)
            conn.execute("PRAGMA foreign_keys=ON")
            conn.create_function("nexus_runtime_writer_v1", 0, lambda: 1)
            conn.create_function("nexus_connection_policy_v1", 0, lambda: 1)
            conn.create_function("nexus_agent_execution_policy_v1", 0, lambda: 1)
            conn.create_function("nexus_runtime_policy_defaults_v1", 0, lambda: 1)
            conn.create_function("project_label", 2, project_label, deterministic=True)
            # Additive capability for proof-aware external work mutations.
            # Already-open writer-v1 connections do not acquire this marker.
            conn.create_function("nexus_runtime_external_work_v1", 0, lambda: 1)
            conn.create_function("nexus_runtime_owner_id", 0,
                lambda: self._runtime_owner[0] if self._runtime_owner else None)
            conn.create_function("nexus_runtime_owner_epoch", 0,
                lambda: self._runtime_owner[1] if self._runtime_owner else None)
            if self._config.feature_harness_integrations and conn.execute("PRAGMA synchronous").fetchone()[0] < 2:
                conn.close()
                raise OktoNexusError(ErrorCode.CONFIG_ERROR,
                    "Durable runtime writes require SQLite synchronous=FULL or stronger.", {})
            return conn
        except sqlite3.Error as exc:
            raise OktoNexusError(
                ErrorCode.DB_ERROR,
                "Failed to open SQLite connection.",
                {"db_path": str(self._config.db_path), "reason": str(exc)},
                retryable=is_retryable_db_exception(exc),
            ) from exc

    @staticmethod
    def _enable_wal(conn: sqlite3.Connection) -> None:
        """``PRAGMA journal_mode=WAL`` with a short bounded retry.

        The one-time conversion of a fresh database to WAL needs an exclusive
        lock, and SQLite can return SQLITE_BUSY on this path WITHOUT consulting
        ``busy_timeout`` (deadlock avoidance) - so N processes bootstrapping
        the same new database would race. An already-WAL database answers the
        pragma lock-free, making this a no-op on every later connection.
        """
        for attempt in range(_WAL_RETRY_ATTEMPTS):
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                return
            except sqlite3.OperationalError as exc:
                last_attempt = attempt >= _WAL_RETRY_ATTEMPTS - 1
                if not is_retryable_db_exception(exc) or last_attempt:
                    raise
                time.sleep(_WAL_RETRY_SLEEP_SECONDS)

    def data_version(self) -> int:
        """Cheap cross-process change probe: ``PRAGMA data_version``.

        Two values returned by THIS method differ iff some OTHER connection
        (any process) committed a change to the database in between - exactly
        the "did anything write?" question the long-poll waiter asks between
        sleeps. The probe runs on ONE cached connection because the pragma is
        connection-local (a fresh connection per call would always report the
        same baseline); the connection is pinned read-only via
        ``PRAGMA query_only=ON`` and never opens a transaction, so probing N
        waiters costs N pragma reads and never touches the WAL writer lock.

        Raises ``DB_ERROR`` (retryable when the underlying error is) only when
        the probe cannot answer even after the cached connection is reopened
        once - callers (``SleepPollWaiter``) degrade to scan-per-interval
        rather than failing the wait.
        """
        with self._probe_lock:
            try:
                return self._probe_data_version()
            except sqlite3.Error:
                self._close_probe_conn()
                try:
                    return self._probe_data_version()
                except sqlite3.Error as exc:
                    self._close_probe_conn()
                    raise OktoNexusError(
                        ErrorCode.DB_ERROR,
                        "PRAGMA data_version probe failed; the change-gating "
                        "connection could not be (re)opened.",
                        {"db_path": str(self._config.db_path), "reason": str(exc)},
                        retryable=is_retryable_db_exception(exc),
                    ) from exc

    def _probe_data_version(self) -> int:
        """Read the pragma on the cached probe connection (open it if needed).

        Caller holds ``_probe_lock``. The connection is shared across threads
        (``check_same_thread=False``) - safe because every use is serialised by
        the lock and consists of a single autocommit pragma read.
        """
        if self._probe_conn is None:
            conn = sqlite3.connect(
                str(self._config.db_path),
                isolation_level=None,
                check_same_thread=False,
            )
            try:
                conn.execute(
                    f"PRAGMA busy_timeout={int(self._config.busy_timeout_ms)}"
                )
                conn.execute("PRAGMA query_only=ON")  # enforced read-only
            except sqlite3.Error:
                conn.close()
                raise
            self._probe_conn = conn
        row = self._probe_conn.execute("PRAGMA data_version").fetchone()
        return int(row[0])

    def _close_probe_conn(self) -> None:
        """Drop the cached probe connection (best-effort close)."""
        if self._probe_conn is not None:
            try:
                self._probe_conn.close()
            except sqlite3.Error:  # pragma: no cover - close never matters
                pass
            self._probe_conn = None

    def change_waiter(self) -> SleepPollWaiter:
        """Build the V1 :class:`Waiter` for this store (see the application port).

        A sleep-poll waiter whose re-scan gate is :meth:`data_version`: the
        long-poll services re-run their SELECT only when a commit happened
        somewhere, instead of once per poll interval. The poll cadence is the
        configured ``poll_interval_ms`` - the same knob the in-service loops
        used before the waiter existed.
        """
        return SleepPollWaiter(
            self.data_version,
            poll_interval_s=self._config.poll_interval_ms / 1000.0,
        )

    def _pool_key(self) -> tuple:
        """State a reusable connection depends on. A change opens a new one.

        It holds the identity of the database file, so a replaced or deleted
        file never keeps serving through a handle to the old file.
        """
        try:
            stat = os.stat(self._config.db_path)
            identity = (stat.st_dev, stat.st_ino)
        except OSError:
            identity = None
        return (identity, int(self._config.busy_timeout_ms), bool(self._config.feature_harness_integrations))

    def _checkout(self):
        """Return ``(connection, release)`` for one unit of work.

        The thread reuses its own connection. A nested unit of work on the same
        thread gets a separate connection, as before pooling, because two
        transactions cannot share one connection.
        """
        key = self._pool_key()
        holder = getattr(self._local, "holder", None)
        with self._pool_lock:
            if holder is not None and holder.busy:
                nested = True
            else:
                nested = False
                if holder is not None and holder.conn is not None and holder.key == key:
                    holder.busy = True
                    return holder.conn, self._releaser(holder)
        if nested:
            return self._open_connection(), lambda conn, reuse: conn.close()
        if holder is not None:
            holder.close()
        holder = _PooledConnection(self._open_connection(shared=True), key)
        holder.busy = True
        with self._pool_lock:
            self._pool.add(holder)
        self._local.holder = holder
        return holder.conn, self._releaser(holder)

    def _releaser(self, holder: _PooledConnection):
        def release(conn: sqlite3.Connection, reuse: bool) -> None:
            if reuse:
                # A unit of work may set ``query_only`` on its connection. The
                # next unit of work on this thread must not inherit it. Without
                # this reset, a later write fails with "readonly database".
                try:
                    conn.execute("PRAGMA query_only=OFF")
                except sqlite3.Error:
                    reuse = False
            with self._pool_lock:
                holder.busy = False
                if not reuse or holder.retire:
                    holder.close()

        return release

    def close(self) -> None:
        """Close the idle reusable connections and the ``data_version`` probe.

        A connection that a unit of work still uses closes when that unit
        ends. The factory stays usable: the next unit of work opens a new one.
        """
        with self._pool_lock:
            for holder in list(self._pool):
                if holder.busy:
                    holder.retire = True
                else:
                    holder.close()
        with self._probe_lock:
            self._close_probe_conn()

    def unit_counts(self) -> tuple:
        """Return ``(read_units, write_units)`` opened since the factory started."""
        with self._count_lock:
            return self._unit_counts[0], self._unit_counts[1]

    def unit_of_work(self, write: bool = True) -> SqliteUnitOfWork:
        """Return a fresh :class:`SqliteUnitOfWork` over this thread's connection.

        ``write=True`` (default) opens with ``BEGIN IMMEDIATE`` so the scope is
        safe for read-then-write sequences under concurrency; pass
        ``write=False`` ONLY for scopes that never write (deferred snapshot
        read that does not queue behind writers).
        """
        mode = bool(self._config.feature_harness_integrations)
        connection, release = self._checkout()

        def renew():
            if bool(self._config.feature_harness_integrations) == mode:
                return None
            release(connection, False)
            return self._checkout()

        with self._count_lock:
            self._unit_counts[1 if write else 0] += 1
        return SqliteUnitOfWork(connection, write=write, before_write=self._sync_runtime_writer_mode,
                               writer_gate=self._writer_gate, busy_timeout_ms=self._config.busy_timeout_ms,
                               release=release, renew=renew)

    def configure_runtime_owner(self, owner_id, epoch, *, clock=None):
        self._runtime_owner = (owner_id, epoch) if owner_id is not None else None
        self._runtime_clock = clock

    def _sync_runtime_writer_mode(self, conn):
        # Register admission mode after acquiring the writer lock. A settings
        # transaction may have changed the config while BEGIN was waiting.
        if self._config.feature_harness_integrations:
            conn.create_function("nexus_runtime_admission_on", 0, lambda: 1)
        if self._runtime_owner is not None and self._runtime_clock is not None:
            # Same write transaction as admission; no filesystem or peer call.
            conn.execute("UPDATE runtime_writer_contract SET admission_enabled="
                "EXISTS(SELECT 1 FROM pragma_function_list WHERE name='nexus_runtime_admission_on' AND builtin=0 AND narg=0) "
                "WHERE singleton=1 AND owner_id=? AND owner_epoch=? AND EXISTS("
                "SELECT 1 FROM runtime_dispatcher_owner o WHERE o.owner_id=runtime_writer_contract.owner_id "
                "AND o.epoch=runtime_writer_contract.owner_epoch AND o.lease_expires_at>?)",
                (*self._runtime_owner, self._runtime_clock.now_iso()))

    def vacuum(self) -> None:
        """Run ``VACUUM`` to rebuild the database and return freed pages.

        Deleting rows (retention pruning) leaves free pages inside the file;
        only ``VACUUM`` shrinks it on disk. It cannot run inside a transaction,
        so it executes on its own autocommit connection (never via a unit of
        work) and briefly takes an exclusive lock - ``busy_timeout`` applies.
        Raises ``DB_ERROR`` (retryable for lock/busy contention) on failure.
        """
        conn = self.get_connection()
        try:
            conn.execute("VACUUM")
        except sqlite3.Error as exc:
            raise OktoNexusError(
                ErrorCode.DB_ERROR,
                "VACUUM failed; the store was not compacted. If the error is "
                "retryable the database was briefly busy - retry once writers "
                "quiesce.",
                {"db_path": str(self._config.db_path), "reason": str(exc)},
                retryable=is_retryable_db_exception(exc),
            ) from exc
        finally:
            conn.close()
