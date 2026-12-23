"""SCWP v1 columnar binary parser, row-level slicer, dictionary compactor & meta recomputer.

Zero third-party dependencies (stdlib only). Strictly aligns with:
  - sku-country-panel-web/web/binary-loader.js (SCWP v1 little-endian layout)
  - sku-country-panel-web/etl/build_snapshot.py (meta.json v2 + dense/sparse CSR finance)
"""
from __future__ import annotations

import array
import gzip
import hashlib
import json
import math
import struct
import sys
from dataclasses import dataclass, field
from typing import Any

SCWP_MAGIC = b"SCWP"
SCWP_VERSION = 1

CAT_FIELDS_U8: tuple[str, ...] = (
    "country", "dept", "loc", "supervisor", "goodsType",
    "productStatus", "salesStatus", "warehouse", "groupName", "bizGroup",
)
CAT_FIELDS_U16: tuple[str, ...] = ("seller", "developer")
CAT_DICT_FIELDS: tuple[str, ...] = CAT_FIELDS_U8 + CAT_FIELDS_U16
CAT_DICT_FIELD_SET: frozenset[str] = frozenset(CAT_DICT_FIELDS)
CAT_U16_SET: frozenset[str] = frozenset(CAT_FIELDS_U16)

DAILY_MATRIX_SECTIONS: frozenset[str] = frozenset({"dailySales", "dailyInv", "dailyVal"})
FIN_SPARSE_VAL_SECTIONS: tuple[str, ...] = ("spRev", "spPreDead", "spOnline", "spMkt", "spCost", "spGross1")
_FIN30_DENSE_FIELDS: tuple[str, ...] = (
    "fin30dRev", "fin30dPreDead", "fin30dOnline", "fin30dMkt", "fin30dCost", "fin30dGross1",
)
_RESERVED_HEADER_KEYS: frozenset[str] = frozenset({"version", "tier", "rowCount", "dayCount", "sections"})


def _pick_tc(candidates: tuple[str, ...], byte_size: int) -> str:
    for tc in candidates:
        if array.array(tc).itemsize == byte_size:
            return tc
    raise RuntimeError(f"No array typecode of size {byte_size} in {candidates}")


_DTYPE_TO_TC: dict[str, str] = {
    "u8": "B", "u16": "H", "u32": _pick_tc(("I", "L"), 4),
    "i16": "h", "i32": _pick_tc(("i", "l"), 4), "f32": "f",
}
_DTYPE_ITEMSIZE: dict[str, int] = {dt: array.array(tc).itemsize for dt, tc in _DTYPE_TO_TC.items()}
_I32_TC = _DTYPE_TO_TC["i32"]


def _array_to_le_bytes(arr: array.array) -> bytes:
    if sys.byteorder != "little":
        arr = array.array(arr.typecode, arr)
        arr.byteswap()
    return arr.tobytes()

def _pad4(n: int) -> int:
    return (n + 3) & ~3

def _safe_ratio(num: float, rev: float) -> float | None:
    return round(num / rev, 6) if rev > 1e-9 else None


def parse_scwp(data: bytes) -> dict[str, Any]:
    """Parse an SCWP v1 binary payload into header metadata and typed section arrays."""
    mv = memoryview(data)
    total_len = len(mv)
    if total_len < 8 or mv[:4].tobytes() != SCWP_MAGIC:
        raise ValueError("Invalid SCWP binary magic header")

    header_len = struct.unpack_from("<I", mv, 4)[0]
    if 8 + header_len > total_len:
        raise ValueError("Truncated SCWP header")

    header = json.loads(mv[8 : 8 + header_len].tobytes().decode("utf-8"))
    if not isinstance(header, dict) or not isinstance(header.get("sections"), list):
        raise ValueError("Malformed SCWP header JSON")

    data_base = 8 + _pad4(header_len)
    sections: dict[str, Any] = {}
    specs: list[dict[str, Any]] = []

    for sec in header["sections"]:
        name, dtype = str(sec["name"]), str(sec["dtype"])
        off = data_base + int(sec["byteOffset"])
        blen, cnt = int(sec["byteLength"]), int(sec["count"])
        if off < data_base or blen < 0 or off + blen > total_len:
            raise ValueError(f"SCWP section out of bounds: {name}")

        raw = mv[off : off + blen]
        if dtype == "utf8":
            if cnt == 0:
                sections[name] = []
            else:
                parts = (raw.tobytes().decode("utf-8") if blen > 0 else "").split("\n")
                if len(parts) != cnt:
                    raise ValueError(f"SCWP utf8 section count mismatch: {name} ({len(parts)} != {cnt})")
                sections[name] = parts
        elif dtype in _DTYPE_TO_TC:
            expected_bytes = cnt * _DTYPE_ITEMSIZE[dtype]
            if blen != expected_bytes:
                raise ValueError(f"SCWP numeric byteLength mismatch: {name} ({blen} != {expected_bytes})")
            arr = array.array(_DTYPE_TO_TC[dtype])
            if blen > 0:
                arr.frombytes(raw)
                if sys.byteorder != "little":
                    arr.byteswap()
            sections[name] = arr
        else:
            raise ValueError(f"Unsupported SCWP section dtype: {dtype}")

        specs.append({"name": name, "dtype": dtype, "count": cnt})

    return {"header": header, "sections": sections, "section_specs": specs}


def pack_scwp(
    tier: str,
    row_count: int,
    day_count: int,
    sections: list[tuple[str, str, bytes, int]],
    extra_meta: dict[str, Any] | None = None,
    version: int = SCWP_VERSION,
) -> bytes:
    """Pack sections into 4-byte-aligned SCWP v1 binary."""
    sec_meta: list[dict[str, Any]] = []
    offset = 0
    for name, dtype, raw, count in sections:
        sec_meta.append({"name": name, "dtype": dtype, "byteOffset": offset, "byteLength": len(raw), "count": count})
        offset += _pad4(len(raw))

    header_obj: dict[str, Any] = {
        "version": version, "tier": tier, "rowCount": row_count, "dayCount": day_count, "sections": sec_meta,
    }
    if extra_meta:
        for k, v in extra_meta.items():
            if k not in _RESERVED_HEADER_KEYS:
                header_obj[k] = v

    header_bytes = json.dumps(header_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    chunks: list[bytes] = [
        SCWP_MAGIC,
        struct.pack("<I", len(header_bytes)),
        header_bytes,
        b"\x00" * (_pad4(len(header_bytes)) - len(header_bytes)),
    ]
    for _name, _dtype, raw, _count in sections:
        chunks.append(raw)
        pad = _pad4(len(raw)) - len(raw)
        if pad:
            chunks.append(b"\x00" * pad)
    return b"".join(chunks)


def _validate_keep_indices(keep_indices: list[int], old_row_count: int) -> None:
    prev = -1
    for ri in keep_indices:
        if ri < 0 or ri >= old_row_count:
            raise ValueError(f"keep_indices out of range: {ri} (rowCount={old_row_count})")
        if ri <= prev:
            raise ValueError("keep_indices must be strictly ascending without duplicates")
        prev = ri


def _slice_daily_matrix(
    src: array.array, dtype: str, old_row_count: int, day_count: int, keep_indices: list[int]
) -> tuple[bytes, int]:
    if not keep_indices or day_count == 0:
        return b"", 0
    out = array.array(_DTYPE_TO_TC[dtype])
    for di in range(day_count):
        base = di * old_row_count
        out.extend(src[base + ri] for ri in keep_indices)
    return _array_to_le_bytes(out), len(out)


def _compact_cat_column(
    col_arr: array.array, old_dict: list[str], field: str, keep_indices: list[int]
) -> tuple[list[str], str, bytes]:
    used_codes = {col_arr[ri] for ri in keep_indices}
    new_dict: list[str] = [""]
    val_to_new: dict[str, int] = {"": 0}
    old_to_new: dict[int, int] = {}

    for old_code, val in enumerate(old_dict):
        if val == "":
            old_to_new[old_code] = 0
        elif old_code in used_codes:
            mapped = val_to_new.get(val)
            if mapped is None:
                mapped = len(new_dict)
                val_to_new[val] = mapped
                new_dict.append(val)
            old_to_new[old_code] = mapped

    new_dtype = "u16" if (field in CAT_U16_SET or len(new_dict) > 255) else "u8"
    remapped = array.array(_DTYPE_TO_TC[new_dtype], (old_to_new.get(col_arr[ri], 0) for ri in keep_indices))
    return new_dict, new_dtype, _array_to_le_bytes(remapped)


def slice_core_scwp(
    core_parsed: dict[str, Any], base_dicts: dict[str, list[str]], keep_indices: list[int]
) -> tuple[bytes, dict[str, list[str]]]:
    """Slice core SCWP binary by ascending keep_indices and compact all 12 categorical dicts."""
    header = core_parsed["header"]
    old_row_count, day_count = int(header["rowCount"]), int(header["dayCount"])
    _validate_keep_indices(keep_indices, old_row_count)

    new_row_count = len(keep_indices)
    sections_in = core_parsed["sections"]
    new_dicts: dict[str, list[str]] = {}
    out_sections: list[tuple[str, str, bytes, int]] = []

    for spec in core_parsed["section_specs"]:
        name, dtype = spec["name"], spec["dtype"]
        src = sections_in[name]
        if name in DAILY_MATRIX_SECTIONS:
            raw, cnt = _slice_daily_matrix(src, dtype, old_row_count, day_count, keep_indices)
            out_sections.append((name, dtype, raw, cnt))
        elif name in CAT_DICT_FIELD_SET:
            c_dict, new_dtype, raw = _compact_cat_column(src, list(base_dicts.get(name) or []), name, keep_indices)
            new_dicts[name] = c_dict
            out_sections.append((name, new_dtype, raw, new_row_count))
        elif dtype == "utf8":
            raw = b"" if new_row_count == 0 else "\n".join(src[ri] for ri in keep_indices).encode("utf-8")
            out_sections.append((name, "utf8", raw, new_row_count))
        else:
            sliced = array.array(_DTYPE_TO_TC[dtype], (src[ri] for ri in keep_indices))
            out_sections.append((name, dtype, _array_to_le_bytes(sliced), new_row_count))

    for field in CAT_DICT_FIELDS:
        new_dicts.setdefault(field, [""])

    extra = {k: v for k, v in header.items() if k not in _RESERVED_HEADER_KEYS}
    core_bin = pack_scwp(
        str(header.get("tier") or "core"), new_row_count, day_count, out_sections,
        extra_meta=extra, version=int(header.get("version") or SCWP_VERSION),
    )
    return core_bin, new_dicts


def slice_trend_scwp(trend_parsed: dict[str, Any], keep_indices: list[int]) -> bytes:
    """Slice extended trend SCWP binary (dailySales/dailyInv/dailyVal) by ascending keep_indices."""
    header = trend_parsed["header"]
    old_row_count, day_count = int(header["rowCount"]), int(header["dayCount"])
    _validate_keep_indices(keep_indices, old_row_count)

    sections_in = trend_parsed["sections"]
    out_sections = [
        (spec["name"], spec["dtype"], *_slice_daily_matrix(sections_in[spec["name"]], spec["dtype"], old_row_count, day_count, keep_indices))
        for spec in trend_parsed["section_specs"]
    ]
    extra = {k: v for k, v in header.items() if k not in _RESERVED_HEADER_KEYS}
    return pack_scwp(
        str(header.get("tier") or "trend"), len(keep_indices), day_count, out_sections,
        extra_meta=extra, version=int(header.get("version") or SCWP_VERSION),
    )


def slice_finance_scwp(fin_parsed: dict[str, Any], keep_indices: list[int]) -> tuple[bytes, int, list[float]]:
    """Slice dense 18 windowed columns and sparse CSR daily finance columns."""
    header = fin_parsed["header"]
    old_row_count, day_count = int(header["rowCount"]), int(header["dayCount"])
    _validate_keep_indices(keep_indices, old_row_count)

    new_row_count = len(keep_indices)
    sections_in = fin_parsed["sections"]
    old_to_new = {old_ri: new_ri for new_ri, old_ri in enumerate(keep_indices)}
    old_day_ptr, old_sp_row = sections_in["dayPtr"], sections_in["spRowIdx"]

    new_day_ptr = array.array(_I32_TC, [0])
    new_sp_row = array.array(_I32_TC)
    new_sp_vals = {name: array.array("f") for name in FIN_SPARSE_VAL_SECTIONS}

    if new_row_count == 0:
        new_day_ptr.extend(0 for _ in range(day_count))
    else:
        src_sp = {name: sections_in[name] for name in FIN_SPARSE_VAL_SECTIONS}
        for d in range(day_count):
            for p in range(old_day_ptr[d], old_day_ptr[d + 1]):
                mapped_ri = old_to_new.get(old_sp_row[p])
                if mapped_ri is not None:
                    new_sp_row.append(mapped_ri)
                    for name in FIN_SPARSE_VAL_SECTIONS:
                        new_sp_vals[name].append(src_sp[name][p])
            new_day_ptr.append(len(new_sp_row))

    sparse_nonzero = len(new_sp_row)
    fin30_sums = [0.0] * 6
    if new_row_count > 0:
        for idx, fname in enumerate(_FIN30_DENSE_FIELDS):
            col = sections_in.get(fname)
            if col is not None:
                fin30_sums[idx] = sum(float(col[ri]) for ri in keep_indices if math.isfinite(float(col[ri])))

    out_sections: list[tuple[str, str, bytes, int]] = []
    for spec in fin_parsed["section_specs"]:
        name, dtype = spec["name"], spec["dtype"]
        if name == "dayPtr":
            out_sections.append(("dayPtr", "i32", _array_to_le_bytes(new_day_ptr), len(new_day_ptr)))
        elif name == "spRowIdx":
            out_sections.append(("spRowIdx", "i32", _array_to_le_bytes(new_sp_row), sparse_nonzero))
        elif name in new_sp_vals:
            out_sections.append((name, "f32", _array_to_le_bytes(new_sp_vals[name]), sparse_nonzero))
        else:
            src = sections_in[name]
            sliced = array.array(_DTYPE_TO_TC[dtype], (src[ri] for ri in keep_indices))
            out_sections.append((name, dtype, _array_to_le_bytes(sliced), new_row_count))

    extra = {k: v for k, v in header.items() if k not in _RESERVED_HEADER_KEYS}
    extra["sparseEntries"] = sparse_nonzero
    fin_bin = pack_scwp(
        str(header.get("tier") or "finance"), new_row_count, day_count, out_sections,
        extra_meta=extra, version=int(header.get("version") or SCWP_VERSION),
    )
    return fin_bin, sparse_nonzero, fin30_sums


@dataclass(frozen=True)
class ScopedScwpBundle:
    """In-memory sliced SCWP v2 snapshot (raw + pre-compressed gzip) for one scope."""
    meta: dict[str, Any]
    meta_raw: bytes; meta_gz: bytes
    core_hash: str; core_raw: bytes; core_gz: bytes
    trend_hash: str; trend_raw: bytes; trend_gz: bytes
    finance_hash: str; finance_raw: bytes; finance_gz: bytes
    row_count: int
    json_parts: dict[str, tuple[bytes, bytes]] = field(default_factory=dict)


def slice_scwp_dataset(
    base_meta: dict[str, Any], core_parsed: dict[str, Any],
    trend_parsed: dict[str, Any] | None, fin_parsed: dict[str, Any] | None,
    keep_indices: list[int], *, gz_level: int = 6,
) -> ScopedScwpBundle:
    """Slice core/trend/finance SCWP binaries and recompute meta.json accurately."""
    base_dicts = base_meta.get("dicts") or {}
    core_raw, new_dicts = slice_core_scwp(core_parsed, base_dicts, keep_indices)
    core_hash = hashlib.sha256(core_raw).hexdigest()[:12]
    core_gz = gzip.compress(core_raw, compresslevel=gz_level, mtime=0)

    trend_hash, trend_raw, trend_gz = "", b"", b""
    if trend_parsed is not None:
        trend_raw = slice_trend_scwp(trend_parsed, keep_indices)
        trend_hash = hashlib.sha256(trend_raw).hexdigest()[:12]
        trend_gz = gzip.compress(trend_raw, compresslevel=gz_level, mtime=0)

    finance_hash, finance_raw, finance_gz, finance_nonzero = "", b"", b"", 0
    fin30_sums = [0.0] * 6
    if fin_parsed is not None:
        finance_raw, finance_nonzero, fin30_sums = slice_finance_scwp(fin_parsed, keep_indices)
        finance_hash = hashlib.sha256(finance_raw).hexdigest()[:12]
        finance_gz = gzip.compress(finance_raw, compresslevel=gz_level, mtime=0)

    csec = core_parsed["sections"]
    sku_col, active_col = csec["sku"], csec["active30d"]
    inv_col, val_col = csec["latestInv"], csec["latestVal"]
    sales_latest_col, sales7_col = csec["latestSales"], csec["sales7d"]
    biz_group_col = csec["bizGroup"]
    old_biz_dict: list[str] = list(base_dicts.get("bizGroup") or [])

    active_rows = in_stock_rows = total_inv = 0
    total_val = total_sales_latest = total_sales_7d = 0.0
    unique_skus: set[str] = set()
    grp_acc: dict[str, dict[str, Any]] = {}

    for ri in keep_indices:
        unique_skus.add(sku_col[ri])
        is_act, inv = active_col[ri] != 0, int(inv_col[ri])
        val, ls, s7 = float(val_col[ri]), float(sales_latest_col[ri]), float(sales7_col[ri])
        if is_act:
            active_rows += 1
        if inv > 0:
            in_stock_rows += 1
            total_inv += inv
            if math.isfinite(val):
                total_val += val
        if math.isfinite(ls):
            total_sales_latest += ls
        if math.isfinite(s7):
            total_sales_7d += s7

        g_code = biz_group_col[ri]
        grp = old_biz_dict[g_code] if 0 <= g_code < len(old_biz_dict) else ""
        if grp:
            ga = grp_acc.setdefault(grp, {"rowCount": 0, "activeRowCount": 0, "inStockRowCount": 0, "totalInv": 0, "totalVal": 0.0})
            ga["rowCount"] += 1
            if is_act:
                ga["activeRowCount"] += 1
            if inv > 0:
                ga["inStockRowCount"] += 1
                ga["totalInv"] += inv
                if math.isfinite(val):
                    ga["totalVal"] += val

    base_groups = base_meta.get("groups") or {}
    new_groups: dict[str, dict[str, Any]] = {}
    for g in [g for g in base_groups if g in grp_acc] + sorted(set(grp_acc) - set(base_groups)):
        ga = grp_acc[g]
        new_groups[g] = {
            **dict(base_groups.get(g) or {}),
            "rowCount": ga["rowCount"], "activeRowCount": ga["activeRowCount"],
            "inStockRowCount": ga["inStockRowCount"], "totalInv": ga["totalInv"],
            "totalVal": round(ga["totalVal"], 2),
        }

    new_meta: dict[str, Any] = {
        **base_meta,
        "rowCount": len(keep_indices), "activeRowCount": active_rows,
        "inStockRowCount": in_stock_rows, "uniqueSkuCount": len(unique_skus),
        "groups": new_groups,
        "files": {
            "core": f"data/core.{core_hash}.bin",
            "trend": f"data/trend.{trend_hash}.bin" if trend_hash else "",
            "finance": f"data/finance.{finance_hash}.bin" if finance_hash else "",
            "coreHash": core_hash, "trendHash": trend_hash, "financeHash": finance_hash,
            "coreBytes": len(core_raw), "coreGzipBytes": len(core_gz),
            "trendBytes": len(trend_raw), "trendGzipBytes": len(trend_gz),
            "financeBytes": len(finance_raw), "financeGzipBytes": len(finance_gz),
            "financeNonZeroEntries": finance_nonzero,
        },
        "summary": {
            "totalInv": total_inv, "totalVal": round(total_val, 2),
            "totalSalesLatest": round(total_sales_latest, 2), "totalSales7d": round(total_sales_7d, 2),
            "fin30dRev": round(fin30_sums[0], 2),
            "fin30dPreDeadMargin": _safe_ratio(fin30_sums[1], fin30_sums[0]),
            "fin30dOnlineMargin": _safe_ratio(fin30_sums[2], fin30_sums[0]),
            "fin30dMktRate": _safe_ratio(fin30_sums[3], fin30_sums[0]),
            "fin30dCostRate": _safe_ratio(fin30_sums[4], fin30_sums[0]),
            "fin30dGross1Margin": _safe_ratio(fin30_sums[5], fin30_sums[0]),
        },
        "dicts": new_dicts,
    }
    meta_raw = json.dumps(new_meta, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    meta_gz = gzip.compress(meta_raw, compresslevel=gz_level, mtime=0)
    return ScopedScwpBundle(
        meta=new_meta, meta_raw=meta_raw, meta_gz=meta_gz,
        core_hash=core_hash, core_raw=core_raw, core_gz=core_gz,
        trend_hash=trend_hash, trend_raw=trend_raw, trend_gz=trend_gz,
        finance_hash=finance_hash, finance_raw=finance_raw, finance_gz=finance_gz,
        row_count=len(keep_indices),
    )
