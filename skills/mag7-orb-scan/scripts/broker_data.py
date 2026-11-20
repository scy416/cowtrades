import json
import re
from decimal import Decimal, InvalidOperation

from lifecycle import ACCOUNT, identity
from phase1 import candles
from risk import RiskError, count, number, timestamp, unique_object
from scan import MAG7
from runtime import BrokerError


def payload(value):
    if isinstance(value, list):
        if any(not isinstance(b, dict) or b.get("type") != "text" for b in value):
            raise BrokerError("unsupported MCP result content", "REQUEST")
        value = "".join(b.get("text", "") for b in value)
    if isinstance(value, str):
        try:
            value = json.loads(value, object_pairs_hook=unique_object)
        except (ValueError, TypeError) as error:
            raise BrokerError("MCP result is truncated or invalid JSON", "REQUEST") from error
    if not isinstance(value, dict) or type(value.get("ret_code")) is not int:
        raise BrokerError("broker result envelope unavailable", "REQUEST")
    if value["ret_code"] != 0:
        raise BrokerError("broker code %s: %s" % (value["ret_code"], value.get("ret_msg", "")))
    if not isinstance(value.get("data"), dict):
        raise BrokerError("broker data object unavailable", "REQUEST")
    return value


def numeric(value, field, minimum=None):
    if isinstance(value, str):
        try:
            value = float(Decimal(value))
        except (InvalidOperation, ValueError, OverflowError) as error:
            raise RiskError(field + " is not a broker numeric value") from error
    return number(value, field, minimum)


def account(value):
    rows = payload(value)["data"].get("accounts")
    if not isinstance(rows, list):
        raise BrokerError("account list unavailable", "REQUEST")
    selected = [r for r in rows if isinstance(r, dict) and str(r.get("account_id")) == str(ACCOUNT)]
    if len(selected) != 1:
        raise BrokerError("competition account missing or duplicated")
    identity({"account": selected[0]})
    return selected[0]


def quotes(value):
    rows = payload(value)["data"].get("snapshot_list")
    if not isinstance(rows, list):
        raise BrokerError("snapshot list unavailable", "REQUEST")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("code"), str) or row["code"] in result:
            raise BrokerError("invalid or duplicate snapshot identity", "REQUEST")
        result[row["code"]] = {"bid": numeric(row.get("bid_price"), "bid_price", 0),
                               "ask": numeric(row.get("ask_price"), "ask_price", 0),
                               "last": numeric(row.get("last_price"), "last_price", 0),
                               "ts": timestamp(row.get("update_time")).isoformat()}
    return result


def history_bars(value, minutes, now):
    rows = payload(value)["data"].get("kline_list")
    if not isinstance(rows, list):
        raise BrokerError("kline list unavailable", "REQUEST")
    converted = []
    for row in rows:
        if not isinstance(row, dict):
            raise BrokerError("kline is not an object", "REQUEST")
        converted.append({"end": timestamp(row.get("time_key")).isoformat(),
                          **{k: numeric(row.get(k), k, 0) for k in ("open", "high", "low", "close", "volume", "turnover")}})
    checked = candles(converted, minutes, now)
    return [{**b, "end": b["end"].isoformat()} for b in checked]


def order_pages(pages):
    if not isinstance(pages, list) or not pages:
        raise BrokerError("order pagination unavailable")
    rows = []
    expected_key = None
    seen_keys = set()
    for index, page in enumerate(pages):
        if page.get("request_next_key") != expected_key:
            raise BrokerError("order page request does not match broker cursor")
        value = payload(page["result"])
        batch = value["data"].get("orders")
        pagination = value.get("pagination")
        if not isinstance(batch, list) or not isinstance(pagination, dict) or type(pagination.get("has_more")) is not bool:
            raise BrokerError("order rows or pagination missing", "REQUEST")
        rows.extend(batch)
        more = pagination["has_more"]
        if not more:
            if index != len(pages) - 1:
                raise BrokerError("unexpected pages after terminal cursor")
            return rows
        expected_key = pagination.get("next_key")
        if not isinstance(expected_key, str) or not expected_key or expected_key in seen_keys:
            raise BrokerError("invalid or repeated order cursor")
        seen_keys.add(expected_key)
    raise BrokerError("broker order history truncated; next page required")


def order_request(operation, fields, verified_account):
    identity({"account": verified_account})
    args = {"acc_id": str(ACCOUNT), "market": 100}
    if operation == "cancel":
        oid = fields.get("order_id")
        if not isinstance(oid, str) or not oid:
            raise RiskError("cancel requires an exact broker order ID")
        return {"tool": "sim_trade_cancel_order", "arguments": {**args, "order_id": oid}}
    if operation != "submit":
        raise RiskError("unsupported broker mutation")
    symbol = fields.get("symbol")
    match = re.fullmatch(r"US\.([A-Z]+)(?:\d{6}[CP]\d+)?", symbol or "")
    if not match or match[1] not in MAG7:
        raise RiskError("order symbol outside Mag 7")
    side = {"BUY": 1, "SELL": 2}.get(fields.get("side"))
    kind = {"LIMIT": 1, "MARKET": 3}.get(fields.get("order_type"))
    quantity = count(fields.get("quantity"), "order quantity")
    if side is None or kind is None or quantity < 1:
        raise RiskError("order side, type or quantity invalid")
    text = fields.get("text")
    if not isinstance(text, str) or not text.startswith("P1:") or len(text.encode("utf-8")) > 100:
        raise RiskError("bounded Phase 1 order text required")
    args.update(symbol=symbol, order_side=side, order_type=kind, qty=str(quantity), text=text)
    if kind == 1:
        price = number(fields.get("price"), "limit price", 0.000001)
        args["price"] = format(Decimal(str(price)), "f")
    elif fields.get("price") is not None:
        raise RiskError("market order must not carry a limit price")
    return {"tool": "sim_trade_input_order", "arguments": args}


def empty_snapshot(account_result, cash_result, position_result, pages, now):
    verified = account(account_result)
    cash = payload(cash_result)["data"]
    positions = payload(position_result)["data"].get("positions")
    if not isinstance(positions, list):
        raise BrokerError("position list unavailable", "REQUEST")
    orders = order_pages(pages)
    if positions or orders:
        raise BrokerError("nonempty broker status/fill schema requires a verified adapter", "REQUEST")
    realized = cash.get("realized_profit")
    unrealized = cash.get("unrealized_profit")
    return {"account": verified, "now_utc": timestamp(now).isoformat(),
            "orders_complete": True, "positions_complete": True, "orders": [], "positions": [],
            "net_assets": numeric(cash.get("total_asset"), "total_asset", 0),
            "cash_available": max(0, numeric(cash.get("balance"), "balance", 0) - numeric(cash.get("hold"), "hold", 0)),
            "today_realized": 0 if realized is None else numeric(realized, "realized_profit"),
            "unrealized": 0 if unrealized is None else numeric(unrealized, "unrealized_profit"),
            "kill": False}
