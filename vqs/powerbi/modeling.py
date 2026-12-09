"""Modeling MCP port: primary read-only model/readiness/scoped DAX interface.

No new ADOMD requirement: all live-model access goes through the
Microsoft powerbi-modeling-mcp stdio server (optional dependency —
absent launcher blocks live paths, never offline ones). Every query
binds its scope (model identity, roles, filters, period, source) into
the returned context so later lanes can prove — or fail to prove —
that two answers share a scope. Scope *equality* alone never proves
answer preservation (GOAL 14, repair lane): answers compare by content.

Readiness separates steady refresh from first-open/loading instability
by querying twice: identical row evidence means repeatable; drift or
empty means unpopulated. Roles inject via MCP impersonation (real);
filters/period bind as recorded scope (compared, not injected).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from importlib import metadata as _metadata
from typing import Any, Protocol


class ModelingError(OSError):
    """Live-model access failed; capture maps this to blocked uniformly."""


class ModelBindingUnavailable(ModelingError):
    """No semantic engine can currently be bound to the exact Desktop PID."""


@dataclass(frozen=True)
class ModelingScope:
    """Bound scope for a readiness probe or scoped query (all optional)."""

    model: str | None = None
    roles: tuple[str, ...] = ()
    filters: Any = None
    period: str | None = None
    source_sha256: str | None = None

    def as_dict(self) -> dict[str, Any]:
        doc = asdict(self)
        doc["roles"] = list(self.roles)
        return doc


class ModelingPort(Protocol):
    """Injectable live-model surface; fakes implement this in tests."""

    def connect(self) -> dict[str, Any]:
        """Bind one local model; raise ModelingError when ambiguous/absent."""
        ...  # pragma: no cover - protocol

    def readiness(self, scope: ModelingScope) -> dict[str, Any]:
        """Prove the bound scope is populated and repeatable."""
        ...  # pragma: no cover - protocol

    def query_scoped(self, dax: str, scope: ModelingScope,
                     max_rows: int = 100) -> dict[str, Any]:
        """Run DAX with bound scope; answers carry their context echo."""
        ...  # pragma: no cover - protocol

    def close(self) -> None:
        """Release the server process, if any."""
        ...  # pragma: no cover - protocol


_request_id_lock = threading.Lock()


def _request_id() -> str:
    with _request_id_lock:
        _request_id.counter += 1
        return f"vqs-{_request_id.counter}"


_request_id.counter = 0


class StdioModelingClient:
    """JSON-RPC stdio client for powerbi-modeling-mcp (lazy spawn)."""

    def __init__(self, command: tuple[str, ...] | list[str] | None = None,
                 timeout: int = 60, target_pid: int | None = None) -> None:
        # F05: the documented launch mode passes --start; a bare binary
        # spawn is unsupported. An explicit command overrides wholesale.
        self._command = (list(command) if command
                         else ["powerbi-modeling-mcp", "--start"])
        self._timeout = timeout
        self._process: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._model: str | None = None
        if (target_pid is not None and
                (type(target_pid) is not int or target_pid <= 0)):
            raise ModelingError("target_pid must be a positive Desktop PID")
        self._target_pid = target_pid

    def _ensure_process(self) -> subprocess.Popen[str]:
        if self._process is not None and self._process.poll() is None:
            return self._process
        binary = self._command[0]
        if "/" not in binary and "\\" not in binary and shutil.which(binary) is None:
            raise ModelingError(f"modeling launcher not on PATH: {binary}")
        command = list(self._command)
        # Windows npm creates an extensionless shell shim and a runnable
        # .cmd batch wrapper. CreateProcess cannot launch the former.
        if os.name == "nt" and not os.path.splitext(binary)[1]:
            batch = shutil.which(binary + ".cmd")
            if batch:
                command[0] = batch
        try:
            self._process = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True,
                encoding="utf-8", errors="replace", bufsize=1)
        except OSError as exc:
            raise ModelingError(f"cannot start modeling server: {exc}") from exc
        assert self._process.stdin is not None
        assert self._process.stdout is not None
        self._handshake(self._process)
        return self._process

    def _handshake(self, process: subprocess.Popen[str]) -> None:
        """MCP initialize/initialized; the tools capability is required."""
        assert process.stdin is not None and process.stdout is not None
        try:
            client_version = _metadata.version(
                "visual-quality-system")
        except _metadata.PackageNotFoundError:
            client_version = "0.0.0"
        rid = _request_id()
        hello = json.dumps({"jsonrpc": "2.0", "id": rid,
                            "method": "initialize",
                            "params": {
                                "protocolVersion": "2024-11-05",
                                "capabilities": {},
                                "clientInfo": {
                                    "name": "vqs",
                                    "version": client_version}}})
        deadline = time.monotonic() + self._timeout
        try:
            self._write_line(process, hello, deadline)
        except (OSError, ValueError) as exc:
            self._kill()
            raise ModelingError(
                f"modeling handshake write failed: {exc}") from exc
        response = self._read_response(process, rid, deadline)
        if "error" in response:
            self._kill()
            raise ModelingError(
                f"modeling initialize error: {response['error']}")
        result = response.get("result")
        if not isinstance(result, dict):
            self._kill()
            raise ModelingError(
                "modeling handshake returned no result object")
        negotiated = result.get("protocolVersion")
        if negotiated != "2024-11-05":
            self._kill()
            raise ModelingError(
                "modeling server negotiated unsupported protocolVersion "
                f"{negotiated!r} (this client speaks 2024-11-05)")
        capabilities = result.get("capabilities")
        if not isinstance(capabilities, dict):
            self._kill()
            raise ModelingError(
                "modeling server returned malformed capabilities: "
                f"{capabilities!r}")
        if not isinstance(capabilities.get("tools"), dict):
            self._kill()
            raise ModelingError(
                "modeling server lacks required tools capability: "
                f"{capabilities!r}")
        try:
            process.stdin.write(json.dumps(
                {"jsonrpc": "2.0",
                 "method": "notifications/initialized"}) + "\n")
            process.stdin.flush()
        except (OSError, ValueError) as exc:
            self._kill()
            raise ModelingError(
                f"modeling initialized notify failed: {exc}") from exc

    def _call(self, tool: str, request: dict[str, Any]) -> Any:
        """One tools/call round-trip; parsed result payload or ModelingError.

        T14: one deadline bounds the whole round-trip including the
        write, so a server that stops reading cannot wedge the
        client past the pipe buffer.
        """
        with self._lock:
            process = self._ensure_process()
            assert process.stdin is not None and process.stdout is not None
            rid = _request_id()
            message = json.dumps({"jsonrpc": "2.0", "id": rid,
                                  "method": "tools/call",
                                  "params": {"name": tool,
                                             "arguments": {"request": request}}})
            deadline = time.monotonic() + self._timeout
            try:
                self._write_line(process, message, deadline)
            except (OSError, ValueError) as exc:
                raise ModelingError(f"modeling server write failed: {exc}") from exc
            response = self._read_response(process, rid, deadline)
            if "error" in response:
                detail = response["error"]
                raise ModelingError(f"modeling {tool} error: {detail}")
            return self._payload(response.get("result"), tool)

    def _write_line(self, process: subprocess.Popen[str], text: str,
                    deadline: float) -> None:
        """Write one line under the round-trip deadline (T14).

        The write runs on a worker thread: when the server stops
        reading and the pipe fills, the deadline still fires instead
        of blocking forever. Timeout kills the transport and reaps
        the worker.
        """
        assert process.stdin is not None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            self._kill()
            raise ModelingError("modeling server write timed out")
        box: dict[str, Any] = {}
        worker = threading.Thread(target=self._write_target,
                                  args=(process.stdin, text + "\n", box),
                                  daemon=True)
        worker.start()
        worker.join(remaining)
        if worker.is_alive():
            self._kill()
            worker.join(5)
            raise ModelingError("modeling server write timed out")
        if "error" in box:
            raise ModelingError(
                f"modeling server write failed: {box['error']}") from None

    @staticmethod
    def _write_target(stream: Any, text: str, box: dict[str, Any]) -> None:
        try:
            stream.write(text)
            stream.flush()
        except (OSError, ValueError) as exc:
            box["error"] = exc

    def _read_response(self, process: subprocess.Popen[str],
                       rid: str, deadline: float) -> dict[str, Any]:
        """Read until the response bearing rid; skip interleaved frames.

        S18: legal logging/progress notifications (and any other
        id-less or foreign-id frame) preceding the matching response
        are consumed, never mistaken for the answer. One overall
        deadline bounds the whole wait, so an endless notification
        stream still times out instead of hanging.
        T13: a matching id alone proves nothing — the frame must be
        a well-formed JSON-RPC 2.0 response (version tag, no method,
        exactly one of result/error) or the transport fails closed.
        """
        while True:
            line = self._read_line(process, deadline)
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except ValueError:
                self._kill()
                raise ModelingError(
                    "modeling server is not JSON: "
                    f"{line[:200]}")
            if not isinstance(message, dict):
                self._kill()
                raise ModelingError(
                    "modeling server sent a malformed frame")
            if message.get("id") != rid:
                # Foreign or id-less frame (notification, stale
                # response, unexpected request): consumed explicitly,
                # never trusted as this call's answer.
                continue
            if (message.get("jsonrpc") != "2.0" or "method" in message
                    or ("result" in message) == ("error" in message)):
                self._kill()
                raise ModelingError(
                    "modeling server sent a malformed response frame")
            return message

    def _read_line(self, process: subprocess.Popen[str],
                   deadline: float) -> str:
        assert process.stdout is not None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            self._kill()
            raise ModelingError("modeling server timed out or closed")
        box: dict[str, Any] = {}
        worker = threading.Thread(target=self._read_target,
                                  args=(process.stdout, box), daemon=True)
        worker.start()
        worker.join(remaining)
        if worker.is_alive() or "error" in box:
            self._kill()
            raise ModelingError("modeling server timed out or closed")
        line = box.get("line", "")
        if not line:
            self._kill()
            raise ModelingError("modeling server closed the stream")
        return line

    @staticmethod
    def _read_target(stream: Any, box: dict[str, Any]) -> None:
        try:
            box["line"] = stream.readline()
        except (OSError, ValueError) as exc:
            box["error"] = exc

    def _payload(self, result: Any, tool: str) -> Any:
        if not isinstance(result, dict):
            raise ModelingError(f"modeling {tool} returned no result object")
        if result.get("isError"):
            detail = result.get("content", result)
            raise ModelingError(
                f"modeling {tool} tool error (isError=true): {detail!r}")
        content = result.get("content", [])
        if not isinstance(content, list) or not content:
            raise ModelingError(f"modeling {tool} returned no content")
        first = content[0] if isinstance(content[0], dict) else {}
        text = first.get("text", "")
        if not isinstance(text, str) or not text:
            raise ModelingError(f"modeling {tool} returned empty content")
        try:
            return json.loads(text)
        except ValueError as exc:
            raise ModelingError(
                f"modeling {tool} returned non-JSON content: {text[:200]}"
            ) from exc

    def _kill(self) -> None:
        # Order matters: kill and reap first (this EOFs the pipes and
        # releases any thread blocked in readline), close handles after.
        # Closing a pipe with a pending blocking read hangs on Windows.
        process, self._process = self._process, None
        if process is None:
            return
        if process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass
        try:
            process.wait(timeout=5)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        for stream in (process.stdin, process.stdout):
            try:
                if stream is not None:
                    stream.close()
            except (OSError, ValueError):
                pass

    def close(self) -> None:
        with self._lock:
            process, self._process = self._process, None
        if process is not None:
            try:
                if process.stdin is not None:
                    process.stdin.close()
                process.wait(timeout=5)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                except OSError:
                    pass

    @staticmethod
    def _vendor_data(payload: Any, operation: str) -> Any:
        """Extract Microsoft tool data envelopes; retain older fakes."""
        if isinstance(payload, dict):
            if payload.get("success") is False:
                raise ModelingError(
                    f"Microsoft {operation} failed: {str(payload.get('message', ''))[:180]}")
            if "data" in payload and "operation" in payload:
                return payload["data"]
        return payload

    @staticmethod
    def _desktop_owner_pid(instance: dict[str, Any]) -> int:
        """OS-attested parent Desktop PID of Microsoft's msmdsrv process."""
        from .processes import ProcessOwnershipError, desktop_owner_pid

        engine = instance.get("processId")
        try:
            return desktop_owner_pid(engine)
        except ProcessOwnershipError as exc:
            raise ModelingError(f"cannot prove semantic engine owner: {exc}") from exc

    def connect(self) -> dict[str, Any]:
        """Bind a model owned by the selected Desktop PID, never engine PID."""
        payload = self._vendor_data(
            self._call("connection_operations",
                       {"operation": "ListLocalInstances"}),
            "ListLocalInstances")
        if isinstance(payload, list):
            instances = payload
        elif isinstance(payload, dict):
            instances = payload.get("instances", [])
        else:
            raise ModelingError("ListLocalInstances returned no list")
        if not isinstance(instances, list):
            raise ModelingError("ListLocalInstances returned no list")
        if self._target_pid is not None:
            selected = []
            for item in instances:
                if not isinstance(item, dict):
                    continue
                try:
                    owner = self._desktop_owner_pid(item)
                except ModelingError:
                    continue
                if owner == self._target_pid:
                    selected.append(item)
            instances = selected
            if not instances:
                raise ModelBindingUnavailable(
                    f"target Desktop PID {self._target_pid} has no OS-bound "
                    "semantic model instance; refusing another model")
        if not instances:
            raise ModelingError("no local Desktop model instances found")
        if len(instances) != 1:
            raise ModelingError(
                f"several local instances ({len(instances)}); "
                "pass an exact Desktop PID")
        instance = instances[0] if isinstance(instances[0], dict) else {}
        connection = instance.get("connectionString")
        if isinstance(connection, str) and connection.strip():
            # ListLocalInstances is only a local discovery authority. Never
            # allow a returned connectionString to redirect the MCP client
            # or credentials to a nonlocal address.
            match = re.search(
                r"(?:^|;)\s*data\s+source\s*=\s*(localhost|127\.0\.0\.1):(\d{1,5})\s*(?:;|$)",
                connection, re.IGNORECASE)
            if not match or not 1 <= int(match.group(2)) <= 65535:
                raise ModelingError("local MCP instance has unsafe connection host")
            port = int(match.group(2))
            if instance.get("port") is not None and instance["port"] != port:
                raise ModelingError("local MCP instance port disagrees with connection")
            request = {"operation": "Connect", "connectionString": connection}
            server = f"{match.group(1).lower()}:{port}"
        else:
            server = str(_first_key(instance, "server", "dataSource",
                                    "instance", "name"))
            catalog = str(_first_key(instance, "database", "initialCatalog",
                                     "catalog", "databaseName"))
            if not server or not catalog:
                raise ModelingError(
                    "local instance lacks server/database or a connection string")
            request = {"operation": "Connect", "dataSource": server,
                       "initialCatalog": catalog}
        connected = self._vendor_data(
            self._call("connection_operations", request), "Connect")
        if isinstance(connected, dict) and connected.get("isError"):
            raise ModelingError(f"Connect failed: {connected}")
        identity = (connected if isinstance(connected, str) and connected
                    else str(_first_key(instance, "database",
                                        "initialCatalog", "catalog",
                                        "databaseName")))
        if not identity:
            raise ModelingError("Connect did not establish model identity")
        self._model = f"{server}/{identity}"
        if (self._target_pid is not None
                and self._desktop_owner_pid(instance) != self._target_pid):
            self._model = None
            raise ModelingError("semantic engine Desktop owner changed during connect")
        return {"model": self._model, "server": server,
                "processId": instance.get("processId", instance.get("pid")),
                "enginePid": instance.get("processId"),
                "desktopPid": self._target_pid,
                "database": identity}

    def _stats(self) -> dict[str, Any]:
        payload = self._vendor_data(
            self._call("model_operations", {"operation": "GetStats"}),
            "GetStats")
        if not isinstance(payload, dict):
            raise ModelingError("GetStats returned no object")
        return payload

    def _execute(self, dax: str, scope: ModelingScope,
                 max_rows: int) -> dict[str, Any]:
        request: dict[str, Any] = {"operation": "Execute", "query": dax,
                                   "resultMode": "Inline", "maxRows": max_rows}
        if scope.roles:
            request["impersonation"] = {"roles": list(scope.roles)}
        payload = self._vendor_data(
            self._call("dax_query_operations", request), "Execute")
        if not isinstance(payload, dict):
            raise ModelingError("Execute returned no object")
        return payload

    @staticmethod
    def _rows_of(payload: dict[str, Any]) -> list[Any]:
        rows = payload.get("rows", payload.get("data", []))
        return rows if isinstance(rows, list) else []

    def _check_scope(self, scope: ModelingScope) -> None:
        """Reject scopes the query path cannot honestly bind (F07)."""
        if not isinstance(scope, ModelingScope):
            raise ModelingError(
                f"scope must be a ModelingScope, not {type(scope).__name__}")
        roles = scope.roles
        if (isinstance(roles, str) or not isinstance(roles, (list, tuple))
                or any(not isinstance(role, str) or not role for role in roles)):
            raise ModelingError(f"roles must be a list of nonempty strings: {roles!r}")
        if scope.filters is not None and scope.filters != {}:
            raise ModelingError(
                f"filters are not supported by the modeling query path: {scope.filters!r}")
        if scope.period is not None:
            raise ModelingError(
                f"period is not supported by the modeling query path: {scope.period!r}")
        if scope.model is not None and scope.model != self._model:
            raise ModelingError(
                f"requested model {scope.model!r} differs from connected model {self._model!r}")

    def _list_table_inventory_checked(
        self,
    ) -> tuple[list[str], dict[str, dict[str, Any]], str | None]:
        """Read-only table_operations List discovery with integrity validation.

        Returns ``(names, meta_by_name, error)``. Rejects ModelingError,
        non-list payloads, malformed/blank entries, duplicate table names, and
        self-contradictory declared counts inside the List response.
        """
        try:
            payload = self._vendor_data(
                self._call("table_operations", {"operation": "List"}),
                "List")
        except ModelingError as exc:
            return [], {}, f"table_operations List failed: {exc}"
        declared_list_count: int | None = None
        if isinstance(payload, list):
            entries: Any = payload
        elif isinstance(payload, dict):
            if "tables" in payload or "Tables" in payload:
                entries = payload.get("tables", payload.get("Tables"))
            else:
                return [], {}, "table_operations List payload lacks tables list"
            for count_key in ("TableCount", "tableCount", "count"):
                if count_key in payload:
                    raw_cnt = payload[count_key]
                    if type(raw_cnt) is not int or raw_cnt < 0:
                        return [], {}, f"table_operations List reported malformed {count_key}"
                    declared_list_count = raw_cnt
                    break
        else:
            return [], {}, "table_operations List returned unexpected payload shape"
        if not isinstance(entries, list):
            return [], {}, "table_operations List tables field is not a list"
        names, meta, problems = _parse_table_entries(entries)
        if problems:
            return (
                [], {},
                "table_operations List inventory invalid: " + "; ".join(problems[:4]),
            )
        if declared_list_count is not None and declared_list_count != len(names):
            return (
                [],
                {},
                (
                    f"table_operations List count ({declared_list_count}) disagrees "
                    f"with {len(names)} distinct valid table(s)"
                ),
            )
        return names, meta, None

    def _list_table_inventory(self) -> tuple[list[str], dict[str, dict[str, Any]]]:
        """Read-only fallback to discover table names/meta when GetStats is count-only."""
        names, meta, error = self._list_table_inventory_checked()
        if error is not None:
            return [], {}
        return names, meta

    def _count_probes(self, names, scope):
        """Yield repeat observations in table order; ordinary port unchanged."""
        for name in names:
            quoted = name.replace("'", "''")
            probe = f"""EVALUATE ROW("n", COUNTROWS('{quoted}'))"""
            yield name, self._rows_of(self._execute(probe, scope, 10)), self._rows_of(
                self._execute(probe, scope, 10))

    def readiness(
        self,
        scope: ModelingScope,
        *,
        required_tables: tuple[str, ...] | list[str] | None = None,
        require_full_model: bool = False,
    ) -> dict[str, Any]:
        """Prove analytical tables are populated and repeatable (S41-01).

        Probes every required report-bound table (when ``required_tables`` is
        supplied) — plus every remaining model table when
        ``require_full_model`` is True — or every discovered model table twice
        via ``COUNTROWS``. Whenever full-model or unscoped readiness is
        required, reconciles the declared model table count against distinct,
        valid discovered table names, invoking ``table_operations List`` when
        incomplete and failing closed on unresolved, duplicate, malformed, or
        contradictory inventory. Never silently truncates required or
        discovered tables: exceeding the safety bound fails closed with
        ``populated=False``. A populated dimension or helper table can never
        conceal an empty analytical/fact table: any empty non-auxiliary table
        fails closed with ``populated=False``. Explicitly classified auxiliary
        measure-holder tables (e.g. ``columnCount == 0``, or an explicit
        measure-holder name only when column metadata is absent) may be empty
        only when at least one non-auxiliary analytical table is proven
        populated and repeatable. Count-only stats without discoverable named
        tables stay unpopulated (F06).
        """
        if self._model is None:
            self.connect()
        self._check_scope(scope)
        stats = self._stats()
        count, names, shape, meta_by_name, stats_problems = _inspect_table_inventory(stats)
        req_list = [
            t.strip() for t in (required_tables or ())
            if isinstance(t, str) and t.strip()
        ]
        full_model_required = bool(require_full_model) or not req_list
        base: dict[str, Any] = {"method": "modeling-mcp:repeat-query",
                                "scope_echo": scope.as_dict(),
                                "probe_table": names[0] if names else None,
                                "tables_shape": shape}
        if req_list:
            base["required_tables"] = list(req_list)
        if stats_problems and count <= 0:
            return {"populated": False, **base,
                    "detail": "malformed model table inventory: " + "; ".join(stats_problems[:4])}
        if count <= 0:
            return {"populated": False, **base,
                    "detail": "model reports no tables"}

        # Reconcile table inventory against declared count whenever full-model
        # or unscoped readiness is required, when GetStats is count-only, or
        # when explicit required tables are missing from a partial GetStats list.
        folded_stats_names = {n.casefold() for n in names}
        req_missing_from_stats = any(
            req.casefold() not in folded_stats_names for req in req_list
        )
        stats_incomplete = len(names) != count or bool(stats_problems)
        needs_list = (
            not names
            or (full_model_required and stats_incomplete)
            or (req_missing_from_stats and stats_incomplete)
        )
        if needs_list:
            listed_names, listed_meta, list_err = self._list_table_inventory_checked()
            if full_model_required:
                if list_err is not None:
                    if not names:
                        return {
                            "populated": False, **base,
                            "detail": "count-only stats cannot prove populated data; named tables required",
                            "data_rows": None,
                        }
                    return {
                        "populated": False, **base,
                        "declared_table_count": count,
                        "discovered_tables": list(names),
                        "detail": (
                            f"incomplete model table inventory ({len(names)} distinct "
                            f"valid name(s) vs declared count {count}); {list_err}"
                        ),
                    }
                if not listed_names:
                    if not names:
                        return {
                            "populated": False, **base,
                            "detail": "count-only stats cannot prove populated data; named tables required",
                            "data_rows": None,
                        }
                    return {
                        "populated": False, **base,
                        "declared_table_count": count,
                        "discovered_tables": list(names),
                        "detail": (
                            f"incomplete model table inventory ({len(names)} distinct "
                            f"valid name(s) vs declared count {count}); "
                            "table_operations List returned no tables"
                        ),
                    }
                if len(listed_names) != count:
                    return {
                        "populated": False, **base,
                        "declared_table_count": count,
                        "discovered_tables": list(listed_names),
                        "detail": (
                            f"contradictory model table inventory: GetStats declared "
                            f"{count} table(s) but table_operations List returned "
                            f"{len(listed_names)} distinct valid table(s)"
                        ),
                    }
                listed_folded = {n.casefold() for n in listed_names}
                omitted = [n for n in names if n.casefold() not in listed_folded]
                if omitted:
                    return {
                        "populated": False, **base,
                        "declared_table_count": count,
                        "discovered_tables": list(listed_names),
                        "detail": (
                            "contradictory model table inventory: table_operations "
                            "List omits table(s) reported by GetStats: "
                            + ", ".join(omitted)
                        ),
                    }
                merged_meta: dict[str, dict[str, Any]] = {}
                old_meta_folded = {k.casefold(): v for k, v in meta_by_name.items()}
                for lname in listed_names:
                    merged: dict[str, Any] = {}
                    if lname.casefold() in old_meta_folded:
                        merged.update(old_meta_folded[lname.casefold()])
                    if lname in listed_meta:
                        merged.update(listed_meta[lname])
                    if merged:
                        merged_meta[lname] = merged
                names = listed_names
                meta_by_name = merged_meta
                stats_problems = []
                base["probe_table"] = names[0]
            else:
                if list_err is None and listed_names:
                    seen_folded = {n.casefold() for n in names}
                    for lname in listed_names:
                        if lname.casefold() not in seen_folded:
                            names.append(lname)
                            seen_folded.add(lname.casefold())
                    for lname, lmeta in listed_meta.items():
                        meta_by_name[lname] = {**meta_by_name.get(lname, {}), **lmeta}
                    if base["probe_table"] is None and names:
                        base["probe_table"] = names[0]

        if not names:
            return {"populated": False, **base,
                    "detail": "count-only stats cannot prove populated data; named tables required",
                    "data_rows": None}
        if full_model_required and (
            stats_problems
            or len(names) != count
            or len({n.casefold() for n in names}) != len(names)
        ):
            reason = (
                "; ".join(stats_problems[:4])
                if stats_problems
                else f"discovered {len(names)} distinct valid table(s) vs declared count {count}"
            )
            return {
                "populated": False, **base,
                "declared_table_count": count,
                "discovered_tables": list(names),
                "detail": f"incomplete or contradictory model table inventory: {reason}",
            }
        by_folded = {n.casefold(): n for n in names}
        probe_order: list[str] = []
        seen_probe: set[str] = set()
        if req_list:
            missing: list[str] = []
            for req in req_list:
                matched = by_folded.get(req.casefold())
                if matched is None:
                    missing.append(req)
                elif matched not in seen_probe:
                    seen_probe.add(matched)
                    probe_order.append(matched)
            if missing:
                return {"populated": False, **base,
                        "missing_tables": missing,
                        "detail": "required report table(s) missing from live model: "
                                  + ", ".join(missing)}
            if require_full_model:
                for name in names:
                    if name not in seen_probe:
                        seen_probe.add(name)
                        probe_order.append(name)
        else:
            for name in names:
                if name not in seen_probe:
                    seen_probe.add(name)
                    probe_order.append(name)
        if full_model_required and len(probe_order) != count:
            return {
                "populated": False, **base,
                "declared_table_count": count,
                "discovered_tables": list(probe_order),
                "detail": (
                    f"full-model readiness requires probing all {count} declared "
                    f"table(s), but only {len(probe_order)} distinct table(s) resolved"
                ),
            }
        if len(probe_order) > _MAX_READINESS_TABLES:
            return {"populated": False, **base,
                    "required_table_count": len(probe_order),
                    "max_readiness_tables": _MAX_READINESS_TABLES,
                    "detail": (
                        f"readiness requires probing {len(probe_order)} tables, "
                        f"exceeding the {_MAX_READINESS_TABLES}-table bound; "
                        "cannot certify complete table coverage"
                    )}
        table_counts: dict[str, int | None] = {}
        populated_tables: dict[str, int] = {}
        auxiliary_empty: list[str] = []
        empty_analytical: list[str] = []
        no_number_analytical: list[str] = []
        probe_answers: dict[str, list[Any]] = {}
        for probe_table, first, second in self._count_probes(probe_order, scope):
            if first != second:
                return {"populated": False, **base,
                        "probe_table": probe_table,
                        "detail": "probe answers unstable across repeats"}
            data_rows = _count_of(first)
            table_counts[probe_table] = data_rows
            if data_rows is not None and data_rows > 0:
                populated_tables[probe_table] = data_rows
                probe_answers[probe_table] = first
            elif _is_auxiliary_table(probe_table, meta_by_name.get(probe_table)):
                auxiliary_empty.append(probe_table)
            elif data_rows is None:
                no_number_analytical.append(probe_table)
            else:
                empty_analytical.append(probe_table)
        if empty_analytical or no_number_analytical:
            unpopulated = empty_analytical + no_number_analytical
            first_bad = unpopulated[0]
            if no_number_analytical and not empty_analytical and not populated_tables:
                detail = (f"COUNTROWS probe on '{first_bad}' "
                          "returned no number (model may be unrefreshed)")
            elif populated_tables:
                detail = (f"analytical table(s) have no rows: {', '.join(unpopulated)} "
                          "(populated dimension/other tables cannot conceal empty "
                          "analytical tables; model requires refresh)")
            elif len(probe_order) == 1:
                detail = f"table '{first_bad}' has no rows"
            else:
                detail = (f"all {len(unpopulated)} probed analytical table(s) have no rows "
                          f"(first: '{first_bad}'); model requires refresh")
            return {"populated": False, **base,
                    "probe_table": first_bad,
                    "table_counts": table_counts,
                    "probed_tables": sorted(table_counts),
                    "populated_tables": populated_tables,
                    "empty_tables": unpopulated,
                    "auxiliary_empty_tables": auxiliary_empty,
                    "detail": detail}
        if not populated_tables:
            return {"populated": False, **base,
                    "probe_table": probe_order[0],
                    "table_counts": table_counts,
                    "probed_tables": sorted(table_counts),
                    "auxiliary_empty_tables": auxiliary_empty,
                    "detail": "only empty auxiliary tables found; no populated analytical table proven"}
        primary_table = next(iter(populated_tables))
        row_text = json.dumps(
            probe_answers if len(probe_answers) > 1 else probe_answers[primary_table],
            sort_keys=True, ensure_ascii=False, default=str)
        echo = scope.as_dict()
        echo["model"] = echo.get("model") or self._model
        out: dict[str, Any] = {
            "populated": True, **base, "probe_table": primary_table,
            "scope_echo": echo,
            "rowcount": len(probe_answers[primary_table]),
            "data_rows": populated_tables[primary_table],
            "table_counts": table_counts,
            "probed_tables": sorted(table_counts),
            "auxiliary_empty_tables": auxiliary_empty,
            "coverage": "full_model" if full_model_required else "required_tables",
            "query_hash": hashlib.sha256(row_text.encode("utf-8")).hexdigest(),
        }
        if full_model_required:
            out["declared_table_count"] = count
        return out

    def query_scoped(self, dax: str, scope: ModelingScope,
                     max_rows: int = 100) -> dict[str, Any]:
        """Run DAX under bound scope; the answer echoes its full context."""
        if not isinstance(dax, str) or not dax.strip():
            raise ModelingError("DAX text must be a nonempty string")
        if self._model is None:
            self.connect()
        self._check_scope(scope)
        payload = self._execute(dax, scope, max_rows)
        rows = self._rows_of(payload)
        context = scope.as_dict()
        context["model"] = context.get("model") or self._model
        context["query_sha256"] = hashlib.sha256(
            dax.encode("utf-8")).hexdigest()
        return {"rows": rows, "rowcount": len(rows), "context": context}


_MAX_READINESS_TABLES = 256

_AUXILIARY_TABLE_NAMES = frozenset({
    "measures", "measure table", "measuretable",
    "key measures", "keymeasures", "metrics",
    "display measures", "calc measures",
})


def _is_auxiliary_table(name: str, meta: dict[str, Any] | None = None) -> bool:
    """True only for explicitly classified auxiliary/measure-holder tables.

    When live table metadata reports column structure (``columnCount`` or
    ``columns``), require zero columns so no data-bearing table can ever be
    excused by name or leading underscore. Only when metadata omits column
    structure may the narrow measure-holder name allowlist apply.
    """
    if isinstance(meta, dict):
        col_count = meta.get("columnCount", meta.get("ColumnCount"))
        if type(col_count) is int:
            return col_count == 0
        cols = meta.get("columns", meta.get("Columns"))
        if isinstance(cols, list):
            return len(cols) == 0
    cleaned = name.strip().lstrip("_").strip().casefold()
    return cleaned in _AUXILIARY_TABLE_NAMES


def _parse_table_entries(
    entries: list[Any],
) -> tuple[list[str], dict[str, dict[str, Any]], list[str]]:
    """Parse table entries into (distinct valid names, metadata, problems)."""
    names: list[str] = []
    meta: dict[str, dict[str, Any]] = {}
    seen_folded: set[str] = set()
    problems: list[str] = []
    for entry in entries:
        entry_meta: dict[str, Any] | None = None
        if isinstance(entry, str):
            cleaned = entry.strip()
            if not cleaned:
                problems.append("blank table name entry")
                continue
            name = cleaned
        elif isinstance(entry, dict):
            raw_name = entry.get("name", entry.get("Name"))
            if not isinstance(raw_name, str) or not raw_name.strip():
                problems.append("malformed table object entry")
                continue
            name = raw_name.strip()
            entry_meta = entry
        else:
            problems.append(f"malformed table entry ({type(entry).__name__})")
            continue
        folded = name.casefold()
        if folded in seen_folded:
            problems.append(f"duplicate table name '{name}'")
            continue
        seen_folded.add(folded)
        names.append(name)
        if entry_meta is not None:
            meta[name] = entry_meta
    return names, meta, problems


def _inspect_table_inventory(
    stats: dict[str, Any],
) -> tuple[int, list[str], str, dict[str, dict[str, Any]], list[str]]:
    """Return ``(declared_count, valid_distinct_names, shape, meta, problems)``.

    Reconciles explicit count fields (``TableCount``/``tableCount``) with list
    fields (``Tables``/``tables``/``tableNames``) and flags malformed,
    duplicate, or contradictory inventory instead of silently ignoring them.
    """
    raw = stats.get("Tables", stats.get(
        "tables", stats.get("TableCount", stats.get("tableCount", 0))))
    shape = type(raw).__name__
    names: list[str] = []
    meta: dict[str, dict[str, Any]] = {}
    problems: list[str] = []

    explicit_count: int | None = None
    for key in ("TableCount", "tableCount"):
        if key in stats:
            val = stats[key]
            if type(val) is int and val >= 0:
                if explicit_count is not None and explicit_count != val:
                    problems.append(
                        f"contradictory {key} ({val}) vs TableCount ({explicit_count})")
                else:
                    explicit_count = val
            else:
                problems.append(f"malformed {key} ({val!r})")

    if isinstance(raw, bool):
        count = 0
    elif isinstance(raw, int):
        if raw < 0:
            problems.append(f"negative table count ({raw})")
            count = 0
        else:
            count = raw
    elif isinstance(raw, list):
        count = len(raw)
        names, meta, list_problems = _parse_table_entries(raw)
        problems.extend(list_problems)
    elif isinstance(raw, dict):
        raw_cnt = raw.get("count")
        if type(raw_cnt) is int and raw_cnt >= 0:
            count = raw_cnt
        else:
            count = 0
    else:
        count = 0

    if explicit_count is not None:
        if isinstance(raw, list) and explicit_count != len(raw):
            problems.append(
                f"declared TableCount ({explicit_count}) disagrees with "
                f"{len(raw)} Tables entry/entries")
            count = explicit_count
        elif not isinstance(raw, list) and count != explicit_count:
            count = explicit_count

    if "tableNames" in stats:
        declared = stats.get("tableNames")
        if not isinstance(declared, list):
            problems.append("malformed tableNames (expected list)")
        else:
            tn_names, tn_meta, tn_problems = _parse_table_entries(declared)
            problems.extend(tn_problems)
            if not names:
                names = tn_names
                meta.update(tn_meta)
            elif {n.casefold() for n in tn_names} != {n.casefold() for n in names}:
                problems.append("tableNames disagrees with Tables list")
    return count, names, shape, meta, problems


def _table_inventory_with_meta(
    stats: dict[str, Any],
) -> tuple[int, list[str], str, dict[str, dict[str, Any]]]:
    """(table count, table names, observed shape, metadata by table name)."""
    count, names, shape, meta, _problems = _inspect_table_inventory(stats)
    return count, names, shape, meta


def _table_inventory(stats: dict[str, Any]) -> tuple[int, list[str], str]:
    """(table count, table names, observed shape) across GetStats shapes."""
    count, names, shape, _meta = _table_inventory_with_meta(stats)
    return count, names, shape


def _count_of(rows: list[Any]) -> int | None:
    """The single number of a COUNTROWS probe answer, else None."""
    if len(rows) != 1 or not isinstance(rows[0], dict) or len(rows[0]) != 1:
        return None
    value = next(iter(rows[0].values()))
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _first_key(mapping: dict[str, Any], *names: str) -> Any:
    """First present non-empty value across plausible response keys."""
    for name in names:
        value = mapping.get(name)
        if value:
            return value
    return ""


def scope_from_dict(data: Any) -> ModelingScope:
    """Build a scope from untrusted input; malformed presence raises.

    R21/D14: absent (None) means unconstrained, but a present field
    with the wrong shape raises instead of silently narrowing — a
    malformed scope must never broaden into an unscoped query.
    """
    if data is None:
        return ModelingScope()
    if not isinstance(data, dict):
        raise TypeError(
            f"scope must be a mapping, not {type(data).__name__}")
    if "model" in data and data["model"] is not None \
            and not isinstance(data["model"], str):
        raise TypeError(
            f"scope model must be a string, not {data['model']!r}")
    roles: tuple[str, ...] = ()
    if "roles" in data and data["roles"] is not None:
        raw_roles = data["roles"]
        if isinstance(raw_roles, str) \
                or not isinstance(raw_roles, (list, tuple)):
            raise TypeError(
                "scope roles must be a list of nonempty strings, "
                f"not {raw_roles!r}")
        for role in raw_roles:
            if not isinstance(role, str) or not role:
                raise ValueError(
                    "scope roles must be a list of nonempty strings, "
                    f"not {raw_roles!r}")
        roles = tuple(raw_roles)
    if "filters" in data and data["filters"] is not None \
            and not isinstance(data["filters"], dict):
        raise TypeError(
            f"scope filters must be a mapping, not {data['filters']!r}")
    if "period" in data and data["period"] is not None \
            and not isinstance(data["period"], str):
        raise TypeError(
            f"scope period must be a string, not {data['period']!r}")
    if "source_sha256" in data and data["source_sha256"] is not None \
            and not isinstance(data["source_sha256"], str):
        raise TypeError(
            "scope source_sha256 must be a string, "
            f"not {data['source_sha256']!r}")
    return ModelingScope(
        model=data.get("model"),
        roles=roles,
        filters=data.get("filters"),
        period=data.get("period"),
        source_sha256=data.get("source_sha256"))


def compare_scope(expected: ModelingScope,
                  actual: dict[str, Any]) -> list[str]:
    """Names of bound scope fields that differ (model/roles/filters/period).

    source_sha256 is deliberately NOT compared here: source binding is
    enforced by capture's pre/post source_digest equality check, while
    this compares live-model scope only.
    """
    mismatches = []
    if expected.model is not None and actual.get("model") != expected.model:
        mismatches.append("model")
    if expected.roles and list(expected.roles) != list(
            actual.get("roles", []) or []):
        mismatches.append("roles")
    if expected.filters is not None and actual.get("filters") != expected.filters:
        mismatches.append("filters")
    if expected.period is not None and actual.get("period") != expected.period:
        mismatches.append("period")
    return mismatches
