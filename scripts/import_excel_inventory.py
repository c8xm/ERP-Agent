"""Import Excel (.xlsx) or CSV inventory sheet into ERP-Agent BuiltInERP.

Usage:
    uv run python scripts/import_excel_inventory.py "C:\\path\\to\\stock.xlsx" --tenant default
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from erp_agent.adapters.erp.builtin.connector import BuiltInERPConnector
from erp_agent.core.config import get_settings
from erp_agent.db.base import Base
from erp_agent.db.models import ProductSKU, Warehouse
from erp_agent.db.session import build_async_engine
from erp_agent.ports.erp import (
    InventoryMovementRequest,
    SKUCreateRequest,
    WarehouseCreateRequest,
)

_SKU_COLS = ("sku_code", "sku", "编码", "货号", "型号", "商品编码", "产品型号")
_NAME_COLS = ("name", "品名", "商品名称", "名称", "产品名称", "产品", "规格")
_QTY_COLS = ("qty", "quantity", "stock", "库存", "现货", "数量", "现货数量", "可用库存")
_LIST_PRICE_COLS = ("list_price", "price", "售价", "牌价", "单价", "零售价")
_COST_PRICE_COLS = ("cost_price", "cost", "成本", "成本价", "进价")


def _find_col(headers: list[str], candidates: tuple[str, ...]) -> int | None:
    lowered = [h.strip().lower() for h in headers]
    for cand in candidates:
        c = cand.lower()
        for idx, h in enumerate(lowered):
            if c == h or c in h:
                return idx
    return None


def _parse_decimal(raw: Any, default: Decimal = Decimal("0")) -> Decimal:
    if raw is None or str(raw).strip() == "":
        return default
    cleaned = str(raw).replace("¥", "").replace("￥", "").replace(",", "").strip()
    try:
        val = Decimal(cleaned)
        return val if val >= 0 else default
    except InvalidOperation:
        return default


def _parse_int(raw: Any) -> int:
    if raw is None or str(raw).strip() == "":
        return 0
    try:
        return max(0, int(float(str(raw).replace(",", "").strip())))
    except ValueError:
        return 0


def read_rows(file_path: Path) -> list[dict[str, Any]]:
    suffix = file_path.suffix.lower()
    raw_rows: list[list[Any]] = []

    if suffix == ".csv":
        with file_path.open("r", encoding="utf-8-sig", newline="") as f:
            raw_rows = list(csv.reader(f))
    elif suffix in {".xlsx", ".xlsm"}:
        wb = load_workbook(file_path, read_only=True, data_only=True)
        ws = wb.active
        if ws is not None:
            for row in ws.iter_rows(values_only=True):
                raw_rows.append(list(row))
        wb.close()
    else:
        raise ValueError(f"Unsupported file type '{suffix}'. Use .xlsx or .csv.")

    # Find first non-empty header row
    header_idx = 0
    while header_idx < len(raw_rows) and not any(
        cell is not None and str(cell).strip() for cell in raw_rows[header_idx]
    ):
        header_idx += 1
    if header_idx >= len(raw_rows):
        return []

    headers = [str(c or "").strip() for c in raw_rows[header_idx]]
    sku_i = _find_col(headers, _SKU_COLS)
    name_i = _find_col(headers, _NAME_COLS)
    qty_i = _find_col(headers, _QTY_COLS)
    list_i = _find_col(headers, _LIST_PRICE_COLS)
    cost_i = _find_col(headers, _COST_PRICE_COLS)

    if sku_i is None and name_i is None:
        raise ValueError(f"Could not detect SKU/name columns in headers: {headers}")

    parsed: list[dict[str, Any]] = []
    for row_num, row in enumerate(raw_rows[header_idx + 1 :], start=header_idx + 2):
        if not any(cell is not None and str(cell).strip() for cell in row):
            continue
        name = (
            str(row[name_i]).strip()
            if name_i is not None and name_i < len(row) and row[name_i]
            else ""
        )
        sku_code = (
            str(row[sku_i]).strip()
            if sku_i is not None and sku_i < len(row) and row[sku_i]
            else f"SKU-{row_num:04d}"
        )
        if not name:
            name = sku_code
        qty = _parse_int(row[qty_i]) if qty_i is not None and qty_i < len(row) else 0
        list_price = (
            _parse_decimal(row[list_i], Decimal("0"))
            if list_i is not None and list_i < len(row)
            else Decimal("0")
        )
        cost_price = (
            _parse_decimal(row[cost_i], Decimal("0"))
            if cost_i is not None and cost_i < len(row)
            else Decimal("0")
        )
        parsed.append(
            {
                "sku_code": sku_code[:64],
                "name": name[:255],
                "qty": qty,
                "list_price": list_price,
                "cost_price": cost_price,
            }
        )
    return parsed


async def import_file(file_path: Path, *, tenant_id: str, warehouse_code: str, db_url: str) -> None:
    if db_url.startswith("sqlite") and ":///" in db_url:
        db_file = db_url.split(":///", 1)[1]
        if db_file and db_file != ":memory:":
            Path(db_file).parent.mkdir(parents=True, exist_ok=True)

    engine = build_async_engine(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    items = await asyncio.to_thread(read_rows, file_path)
    raw_bytes = await asyncio.to_thread(file_path.read_bytes)
    file_hash = hashlib.sha256(raw_bytes).hexdigest()[:12]

    async with factory() as session:
        erp = BuiltInERPConnector(session)
        wh = await session.scalar(
            select(Warehouse).where(
                Warehouse.tenant_id == tenant_id,
                Warehouse.code == warehouse_code,
            )
        )
        if wh is None:
            wh_view = await erp.create_warehouse(
                tenant_id,
                WarehouseCreateRequest(code=warehouse_code, name="主现货仓", is_default=True),
            )
            warehouse_id = wh_view.id
        else:
            warehouse_id = wh.id

        created_skus = 0
        inbounded = 0
        for idx, item in enumerate(items, start=1):
            sku = await session.scalar(
                select(ProductSKU).where(
                    ProductSKU.tenant_id == tenant_id,
                    ProductSKU.sku_code == item["sku_code"],
                )
            )
            if sku is None:
                sku_view = await erp.create_sku(
                    tenant_id,
                    SKUCreateRequest(
                        sku_code=item["sku_code"],
                        name=item["name"],
                        list_price=item["list_price"],
                        cost_price=item["cost_price"],
                    ),
                )
                sku_id = sku_view.id
                created_skus += 1
            else:
                sku_id = sku.id

            if item["qty"] > 0:
                await erp.inbound_stock(
                    tenant_id,
                    InventoryMovementRequest(
                        warehouse_id=warehouse_id,
                        sku_id=sku_id,
                        quantity=item["qty"],
                        idempotency_key=f"excel-import:{file_hash}:{idx}:{item['sku_code']}",
                        reference_type="excel_import",
                        reference_id=file_path.name,
                        operator="excel_importer",
                    ),
                )
                inbounded += 1

    await engine.dispose()
    print(
        f"[OK] Imported {len(items)} rows from '{file_path.name}': "
        f"{created_skus} new SKUs, {inbounded} stock inbound entries (tenant={tenant_id})."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Import Excel/CSV stock into ERP-Agent.")
    parser.add_argument("file", type=Path, help="Path to .xlsx or .csv inventory sheet")
    parser.add_argument("--tenant", default=get_settings().default_tenant_id)
    parser.add_argument("--warehouse", default="MAIN")
    parser.add_argument(
        "--db-url",
        default="sqlite+aiosqlite:///./data/erp_agent_lite.db",
        help="Target database URL (default: SQLite Lite DB)",
    )
    args = parser.parse_args()
    asyncio.run(
        import_file(
            args.file,
            tenant_id=args.tenant,
            warehouse_code=args.warehouse,
            db_url=args.db_url,
        )
    )


if __name__ == "__main__":
    main()
