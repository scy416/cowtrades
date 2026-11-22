import copy
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
sys.path.insert(0, os.path.dirname(__file__))
from broker_data import order_row
from runtime import Runtime
from replay_broker import ReplayBroker

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "friday-20261120-orders.json")


def main(argv):
    with open(FIXTURE, encoding="utf-8") as stream:
        friday = json.load(stream)
    broker = ReplayBroker(now="2026-11-20T16:30:40Z")
    broker.market_clock = "2026-11-20T16:30:40Z"
    broker.cash = float(friday["cash_as_of_1636"]["balance"])
    for symbol, quote in friday["quotes_as_of_1636"].items():
        broker.set_quote(symbol, quote["bid"], quote["ask"])
        broker.quotes[symbol]["ts"] = broker.clock
    broker.orders = copy.deepcopy([order_row(row) for row in friday["orders_as_of_1636"]])
    for position in friday["positions_as_of_1636"]:
        parsed = {"quantity": abs(int(position["qty"])), "side": position["position_side"],
                  "instrument": "STOCK", "underlying": position["code"].split(".")[-1],
                  "fill_price": float(position["cost_price"]),
                  "entry_order_id": next(o["order_id"] for o in broker.orders
                                         if o["symbol"] == position["code"] and o["filled_quantity"])}
        broker.positions[position["code"]] = parsed
    result = Runtime(broker, no_orders=True).run()
    suppressed = [{key: value for key, value in e.items() if key in ("action", "operation", "symbol", "reason", "fields")}
                  for e in result["events"] if e["action"] in ("SUPPRESSED", "EXPECTED", "ERROR")]
    receipt = {"mode": "FRIDAY_REPLAY_NO_ORDERS", "market_clock": broker.market_clock,
               "orders_seen": [(o["order_id"], o["state"], o["filled_quantity"]) for o in broker.orders],
               "positions_seen": sorted(broker.positions), "broker_mutations": len(broker.captured),
               "events": suppressed, "quiet": result["quiet"],
               "positions_after": sorted(p["symbol"] for p in broker.snapshot()["positions"])}
    assert not broker.captured
    with open(argv[1], "w", encoding="utf-8") as stream:
        stream.write(json.dumps(receipt, indent=1) + "\n")
    print(json.dumps({"broker_mutations": receipt["broker_mutations"], "positions_after": receipt["positions_after"],
                      "events": len(receipt["events"])}))


if __name__ == "__main__":
    main(sys.argv)
