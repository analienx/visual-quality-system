"""Bounded local data-content evidence for opt-in design comparison.

No data leaves the local modeling port; retain only checksums, never row
payloads. Import-only, default scope, complete table/column coverage or
refuse. This proves observed table contents, NOT rendered query answers,
live DAX metadata equivalence, or interaction state.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from datetime import UTC, datetime
from pathlib import Path

from ..capture_plan import SNAPSHOT_ATTESTATION_SCHEMA, is_link_or_junction
from ..pbir import source_inventory
from .modeling import ModelingError, ModelingScope, StdioModelingClient
from .processes import desktop_owner_pid

MAX_TABLES = 32
MAX_DESIGN_TABLES = 256
MAX_ROWS = 20_000
MAX_COLUMNS = 256
MAX_CELLS = 200_000
MAX_BYTES = 8 * 1024 * 1024
MAX_FRAME_BYTES = 16 * 1024 * 1024
MAX_OBSERVATION_SECONDS = 180
METHOD = "dax-model-table-checksums-v1"


# Import tables carry an internal hidden RowNumber-<GUID> column that DAX
# cannot reference; it holds no report data, so it is not part of the snapshot.
_QUERYABLE_COLUMNS = 'FILTER(INFO.VIEW.COLUMNS(), [Type] <> "RowNumber")'


class SnapshotLimitError(ModelingError):
    """No complete content proof within the supported local resource bound."""


class SnapshotUnsupportedError(ModelingError):
    """The local row-content producer does not support this modeling mode."""



def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def _records(payload, names, limit):
    """Reject truncated, missing, duplicate/ambiguous or non-scalar cells."""
    if not isinstance(payload, dict) or any(payload.get(k) for k in (
            "truncated", "isTruncated", "hasMoreRows", "error", "errors")):
        raise ModelingError("snapshot query returned incomplete evidence")
    rows = payload.get("rows", payload.get("data"))
    if not isinstance(rows, list) or len(rows) > limit:
        raise ModelingError("snapshot query exceeded its row bound")
    if "rowCount" in payload and (type(payload["rowCount"]) is not int or payload["rowCount"]!=len(rows)):
        raise ModelingError("snapshot result row count contradicts payload")
    expected = set(names)
    result = []
    for row in rows:
        if not isinstance(row, dict):
            raise ModelingError("snapshot row lacks named columns")
        normalized = {}
        for key, value in row.items():
            name = key[1:-1] if isinstance(key, str) and key.startswith("[") and key.endswith("]") else key
            if (name not in expected or name in normalized
                    or type(value) not in (str,int,float,bool,type(None))
                    or (type(value) is float and not math.isfinite(value))):
                raise ModelingError("snapshot row has unsupported column or value")
            normalized[name] = value
        if set(normalized) != expected:
            raise ModelingError("snapshot row omitted a column")
        result.append([normalized[k] for k in names])
    return result


def _identifier(name):
    if (not isinstance(name,str) or not name.strip() or len(name)>256
            or any(ord(c)<32 for c in name) or "]" in name):
        raise ModelingError("unsupported snapshot identifier")
    return name


def _table(name):
    return "'" + _identifier(name).replace("'", "''") + "'"


def _source_model(report):
    info=source_inventory(report)
    if info["issues"] or not info["model_dir"] or not info["model_files"]:
        raise ModelingError("snapshot needs complete referenced local model source")
    root=Path(info["model_dir"])
    if any(is_link_or_junction(p) for p in (root,*root.parents)):
        raise ModelingError("snapshot model path is linked")
    hasher=hashlib.sha256()
    for rel in sorted(info["model_files"]):
        path=root/rel
        if (any(is_link_or_junction(p) for p in (path,*path.parents))
                or not path.resolve().is_relative_to(root.resolve())):
            raise ModelingError("snapshot model file is linked")
        hasher.update(_canonical([rel,hashlib.sha256(path.read_bytes()).hexdigest()]))
    return info["digest"],hasher.hexdigest()


class SnapshotModelingClient(StdioModelingClient):
    """Design-only port. Retain the OS-bound live endpoint internally.

    The readiness/attestation model label names the referenced source-model
    content identity, not the ephemeral localhost port/database name. Each
    observation is independently bound to its live PID and report revision.
    That stable logical identity permits existing capture fingerprints to
    match across isolated copies without relaxing their integrity checks.
    """
    def __init__(self, report, *, target_pid, allow_scoped=False, **kwargs):
        super().__init__(target_pid=target_pid,**kwargs)
        self._report=Path(report)
        self._allow_scoped=allow_scoped
        self._force_scoped=False
        self._engine_pid=None
        self._connection_process=None
        self._observation_deadline=None

    def connect(self):
        proof=super().connect()
        self._engine_pid=proof["enginePid"]
        self._connection_process=self._process
        return proof

    def _require_owner(self):
        if (self._engine_pid is None or self._target_pid is None
                or self._process is None or self._process is not self._connection_process
                or self._process.poll() is not None
                or desktop_owner_pid(self._engine_pid)!=self._target_pid):
            raise ModelingError("snapshot lost its live Desktop model binding")

    @staticmethod
    def _read_target(stream, box):
        # TextIO readline's limit counts characters, so enforce both a
        # bounded character allocation and the actual UTF-8 wire bytes
        # before JSON decoding. Never include a partial frame in errors.
        try:
            line = stream.readline(MAX_FRAME_BYTES+1)
            if len(line)>MAX_FRAME_BYTES or len(line.encode("utf-8"))>MAX_FRAME_BYTES:
                box["error"] = ValueError("snapshot response exceeds transport bound")
            else:
                box["line"] = line
        except (OSError, ValueError, UnicodeError) as exc:
            box["error"] = exc

    def _deadline(self, deadline):
        if self._observation_deadline is not None:
            deadline = min(deadline,self._observation_deadline)
        return deadline

    def _read_line(self, process, deadline):
        return super()._read_line(process,self._deadline(deadline))

    def _write_line(self, process, text, deadline):
        return super()._write_line(process,text,self._deadline(deadline))

    def _call(self, tool, request):
        if tool=="dax_query_operations":
            self.query_count=getattr(self,"query_count",0)+1  # diagnostic only
        if self._observation_deadline is not None and time.monotonic()>=self._observation_deadline:
            raise SnapshotLimitError("snapshot observation time budget exhausted")
        from ..stage_timer import stage
        try:
            with stage("snapshot_queries"):
                result = super()._call(tool,request)
        except ModelingError:
            # The vendor may embed actual query rows in its error payload.
            raise ModelingError(f"snapshot local modeling call failed: {tool}") from None
        if self._observation_deadline is not None and time.monotonic()>=self._observation_deadline:
            raise SnapshotLimitError("snapshot observation time budget exhausted")
        return result

    @staticmethod
    def _vendor_data(payload, operation):
        try:
            return StdioModelingClient._vendor_data(payload,operation)
        except ModelingError:
            raise ModelingError(f"snapshot local modeling operation failed: {operation}") from None

    def _count_probes(self, names, scope):
        # Two complete count vectors instead of two calls per table.
        # The existing readiness validation still evaluates each table and
        # preserves auxiliary/empty/required-table protections.
        for offset in range(0,len(names),MAX_TABLES):
            batch=names[offset:offset+MAX_TABLES]
            aliases = [f"n{i}" for i in range(len(batch))]
            fields = ", ".join(f'"{alias}", COALESCE(COUNTROWS({_table(name)}), 0)'
                               for alias,name in zip(aliases,batch,strict=True))
            query = "EVALUATE ROW(" + fields + ")"
            vectors = [_records(self._execute(query,scope,2),aliases,1) for _ in range(2)]
            if any(len(v)!=1 or any(type(n) is not int or n<0 for n in v[0]) for v in vectors):
                raise ModelingError("snapshot count vector incomplete")
            for i,name in enumerate(batch):
                yield name, [{"[n]":vectors[0][0][i]}], [{"[n]":vectors[1][0][i]}]

    def readiness(self, scope: ModelingScope, *, required_tables=None, require_full_model=False):
        self._observation_deadline=time.monotonic()+MAX_OBSERVATION_SECONDS
        try:
            result=self._snapshot(scope,required_tables=required_tables)
            if time.monotonic()>=self._observation_deadline:
                raise SnapshotLimitError("snapshot observation time budget exhausted")
            return result
        finally:
            self._observation_deadline=None

    def _snapshot(self, scope, *, required_tables=None):
        if scope.roles or scope.filters not in (None,{}) or scope.period is not None or scope.model is not None:
            raise ModelingError("snapshot supports only default unfiltered modeling scope")
        if self._model is None:
            self.connect()
        self._require_owner()
        source,model=_source_model(self._report)
        if source!=scope.source_sha256:
            raise ModelingError("snapshot source revision changed")
        # Inspect mode before issuing data queries; never drive a DirectQuery
        # or Direct Lake model through this local bounded import-only path.
        inventory=_records(self._execute(
            'EVALUATE ROW("n", COALESCE(COUNTROWS(INFO.VIEW.TABLES()), 0), '
            '"c", COALESCE(COUNTROWS(' + _QUERYABLE_COLUMNS + '), 0))',
            scope,2),("n","c"),1)
        if (len(inventory)!=1 or any(type(v) is not int or v<0 for v in inventory[0])
                or inventory[0][0]<1):
            raise ModelingError("snapshot metadata inventory incomplete")
        table_count,column_count=inventory[0]
        if table_count>(MAX_DESIGN_TABLES if self._allow_scoped else MAX_TABLES):
            raise SnapshotLimitError("snapshot metadata inventory exceeds bounds")
        scoped = self._force_scoped or table_count>MAX_TABLES or column_count>MAX_COLUMNS
        if scoped and not self._allow_scoped:
            raise SnapshotLimitError("snapshot metadata inventory exceeds bounds")
        tables=_records(self._execute(
            'EVALUATE SELECTCOLUMNS(INFO.VIEW.TABLES(), "n", [Name], "m", [StorageMode])',
            scope,table_count+1),("n","m"),table_count)
        if len(tables)!=table_count or any(not isinstance(mode,str) or mode.casefold()!="import" for _,mode in tables):
            raise SnapshotUnsupportedError("snapshot only supports fully imported local models")
        names=[_identifier(name) for name,_ in tables]
        if len({n.casefold() for n in names})!=len(names):
            raise ModelingError("snapshot table inventory is ambiguous")
        by_table={name:{} for name in names}
        if not scoped:
            columns=_records(self._execute(
                'EVALUATE SELECTCOLUMNS(' + _QUERYABLE_COLUMNS + ', "t", [Table], "n", [Name], "d", [DataType])',
                scope,MAX_COLUMNS+1),("t","n","d"),MAX_COLUMNS)
            if len(columns)!=column_count:
                raise ModelingError("snapshot column inventory is incomplete")
            by_table={name:{} for name in names}
            for table,name,kind in columns:
                if (table not in by_table or not isinstance(kind,str) or not kind
                        or _identifier(name).casefold() in {c.casefold() for c in by_table[table]}):
                    raise ModelingError("snapshot column inventory is ambiguous")
                by_table[table][name]=kind
        # Existing complete readiness reconciles GetStats/List, required
        # report tables and repeatable counts. Reuse it, not another gate.
        ready=super().readiness(scope,required_tables=required_tables,require_full_model=True)
        if ready.get("populated") is not True:
            return ready
        counts=ready.get("table_counts")
        if (not isinstance(counts,dict) or set(counts)!=set(names)
                or any(n is not None and (type(n) is not int or n<0) for n in counts.values())):
            raise ModelingError("snapshot table inventory differs from full readiness")
        if any(counts[t] is None and by_table[t] for t in names):
            raise ModelingError("snapshot data-bearing table count unknown")
        total_rows=sum(n or 0 for n in counts.values())
        total_cells=sum((counts[t] or 0)*len(by_table[t]) for t in names)
        if scoped or total_rows>MAX_ROWS or total_cells>MAX_CELLS:
            if not self._allow_scoped:
                raise SnapshotLimitError("snapshot exceeds local row/cell budget")
            self._force_scoped=True
            return self._scoped_result(scope,source,model,ready,counts)
        hashes=[]
        used=0
        for table in sorted(names):
            cols=sorted(by_table[table])
            count=counts[table] or 0
            if not cols:
                if count:
                    raise ModelingError("snapshot table has no discoverable columns")
                hashes.append([table,[],0,None])
                continue
            aliases=[f"v{i}" for i in range(len(cols))]
            projection=", ".join(f'"{alias}", {_table(table)}[{name}]'
                                 for alias,name in zip(aliases,cols,strict=True))
            rows=_records(self._execute(f"EVALUATE SELECTCOLUMNS({_table(table)}, {projection})",
                                        scope,max(1,count+1)),aliases,count)
            if len(rows)!=count:
                raise ModelingError("snapshot table count differs from returned rows")
            # Multiset hash is independent of query ordering and retains
            # duplicates, nulls and scalar types. Bound actual serialized bytes.
            row_hashes=[]
            for row in rows:
                raw=_canonical(row)
                used+=len(raw)
                if used>MAX_BYTES:
                    if self._allow_scoped:
                        self._force_scoped=True
                        return self._scoped_result(scope,source,model,ready,counts)
                    raise SnapshotLimitError("snapshot exceeds local byte budget")
                row_hashes.append(hashlib.sha256(raw).hexdigest())
            hashes.append([table,[(name,by_table[table][name]) for name in cols],count,
                           hashlib.sha256(_canonical(sorted(row_hashes))).hexdigest()])
        self._require_owner()
        if _source_model(self._report)!=(source,model):
            raise ModelingError("snapshot source/model changed during read")
        self._normalize_ready(ready,counts,model)
        logical_model=ready["scope_echo"]["model"]
        ready["data_snapshot_attestation"]={
            "schema":SNAPSHOT_ATTESTATION_SCHEMA,
            "snapshot_sha256":hashlib.sha256(_canonical([METHOD,model,hashes])).hexdigest(),
            "method":METHOD,"model":logical_model,"desktop_pid":self._target_pid,
            "source_sha256":source,"observed_utc":datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "attested_by":"modeling_port",
        }
        return ready

    @staticmethod
    def _normalize_ready(ready,counts,model):
        primary = next((name for name in sorted(counts) if (counts[name] or 0)>0),None)
        if primary is None:
            raise ModelingError("snapshot has no populated table")
        ready.update(probe_table=primary,data_rows=counts[primary],rowcount=1,
                     query_hash=hashlib.sha256(_canonical(counts)).hexdigest())
        ready["scope_echo"]={**ready["scope_echo"],"model":"source-model:"+model}
        for key in ("required_tables","probed_tables","auxiliary_empty_tables"):
            if isinstance(ready.get(key),list):
                ready[key]=sorted(ready[key])

    def _scoped_result(self,scope,source,model,ready,counts):
        from .design_probes import METHOD as PROBE_METHOD
        from .design_probes import observe_questions
        digest,coverage=observe_questions(
            self._report,lambda dax,limit:self._execute(dax,scope,limit),_records,_canonical)
        self._require_owner()
        if _source_model(self._report)!=(source,model):
            raise ModelingError("source changed during scoped answer observation")
        if digest is None:
            raise SnapshotLimitError("no complete independent design answers within local budget")
        self._normalize_ready(ready,counts,model)
        ready.update(method=PROBE_METHOD,
                     query_hash=hashlib.sha256(_canonical([model,counts,digest])).hexdigest(),
                     design_answer_coverage=coverage)
        # No snapshot attestation: this is not full content or visual
        # interaction parity. Existing planner must capture fresh pages.
        return ready
