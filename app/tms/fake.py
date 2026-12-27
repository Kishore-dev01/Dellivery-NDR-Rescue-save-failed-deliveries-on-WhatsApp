"""In-process fake of the Dellivery TMS sandbox, faithful to the observed API behaviour.

Used by unit tests, the eval harness and offline demos (TMS_FAKE=true). Supports fault injection:
  * fail_rate:          5xx returned *before* the write is applied
  * lost_response_rate: write applied, then a 5xx returned (the nasty case)
  * rate_limit_per_min: 429 + Retry-After when exceeded
Idempotency keys are scoped per tenant (like the real sandbox), not per AWB.
"""
from __future__ import annotations

import copy
import json
import random
import re
import time
from datetime import date, timedelta
from typing import Any

import httpx

from .. import clock


class FakeTMS:
    def __init__(
        self,
        ndrs: list[dict] | None = None,
        fail_rate: float = 0.0,
        lost_response_rate: float = 0.0,
        rate_limit_per_min: int | None = None,
        seed: int = 7,
        api_key: str = "tms_fake_key",
        unserviceable: set[str] | None = None,
        rate_window_s: float = 60.0,
    ):
        self.rate_window_s = rate_window_s
        self.api_key = api_key
        self.fail_rate = fail_rate
        self.lost_response_rate = lost_response_rate
        self.rate_limit_per_min = rate_limit_per_min
        self.rng = random.Random(seed)
        self.unserviceable = unserviceable or set()
        self.ndrs: dict[str, dict] = {}
        self.shipments: dict[str, dict] = {}
        self.idem: dict[str, tuple[int, dict]] = {}
        self.calls: list[tuple[str, str]] = []
        self.webhooks: list[str] = []
        self._window: list[float] = []
        self._seq = 0
        for n in ndrs or []:
            self.add_ndr(n)

    # --- seeding ---------------------------------------------------------------
    def add_ndr(self, ndr: dict) -> dict:
        n = copy.deepcopy(ndr)
        n.setdefault("status", "open")
        self.ndrs[n["awb"]] = n
        self.shipments[n["awb"]] = {
            "awb": n["awb"],
            "brand": n.get("brand"),
            "status": "NDR",
            "payment_mode": n.get("payment_mode", "COD"),
            "cod_amount": n.get("cod_amount"),
            "address": copy.deepcopy(n.get("address", {})),
            "next_attempt": None,
            "payment_link": None,
            "opted_out": False,
            "timeline": [{"at": n.get("attempted_at") or clock.iso(), "event": "DELIVERY_FAILED", "detail": n.get("reason_code")}],
        }
        return n

    def make_ndr(self, reason_code: str, language: str | None = None, customer_name: str = "Test Customer", **over) -> dict:
        self._seq += 1
        awb = over.pop("awb", f"DLVFAKE{self._seq:06d}")
        ndr = {
            "ndr_id": over.pop("ndr_id", f"NDRFAKE{self._seq:06d}"),
            "awb": awb,
            "brand": over.pop("brand", "Wakefit"),
            "reason_code": reason_code,
            "courier_remark": over.pop("courier_remark", "Phone switched off, no answer at door"),
            "attempt_no": 1,
            "attempted_at": clock.iso(),
            "payment_mode": "COD",
            "cod_amount": over.pop("cod_amount", 799),
            "customer": {"name": customer_name, "phone": over.pop("phone", "9876543210"), "preferred_language": language},
            "address": over.pop("address", {"line1": "12, MG Road", "city": "Chennai", "pincode": "600020"}),
            "items": [{"sku": "SKU1", "name": "Kurta", "qty": 1}],
        }
        ndr.update(over)
        return self.add_ndr(ndr)

    # --- helpers for assertions -------------------------------------------
    def events(self, awb: str, kind: str | None = None) -> list[dict]:
        tl = self.shipments[awb]["timeline"]
        return [e for e in tl if kind is None or e["event"] == kind]

    def writes(self, awb: str) -> list[dict]:
        return [e for e in self.shipments[awb]["timeline"] if e["event"] != "DELIVERY_FAILED"]

    # --- transport ---------------------------------------------------------------
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def _err(self, status: int, code: str, msg: str, headers: dict | None = None) -> httpx.Response:
        return httpx.Response(status, json={"error": {"code": code, "message": msg}}, headers=headers)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        self.calls.append((method, path))
        if path == "/v1/sandbox/tenants":
            return httpx.Response(201, json={"tenant_id": "tfake", "api_key": self.api_key, "ndr_events": len(self.ndrs)})
        if request.headers.get("authorization") != f"Bearer {self.api_key}":
            return self._err(401, "UNAUTHORIZED", "Bad API key")
        if self.rate_limit_per_min:
            now = time.monotonic()
            self._window = [t for t in self._window if now - t < self.rate_window_s]
            if len(self._window) >= self.rate_limit_per_min:
                return self._err(429, "RATE_LIMITED", "Too many requests", {"Retry-After": "1"})
            self._window.append(now)
        body: dict[str, Any] = {}
        if request.content:
            try:
                body = json.loads(request.content)
            except ValueError:
                return self._err(400, "BAD_JSON", "Body is not JSON")
        key = request.headers.get("idempotency-key")
        if method == "POST" and key and key in self.idem:
            status, data = self.idem[key]
            return httpx.Response(status, json=data, headers={"idempotent-replay": "true"})
        if self.fail_rate and self.rng.random() < self.fail_rate:
            return self._err(500, "INTERNAL", "Upstream timeout")
        resp = self._route(method, path, request.url.params, body)
        if method == "POST" and key and resp.status_code < 400:
            self.idem[key] = (resp.status_code, resp.json())
            if self.lost_response_rate and self.rng.random() < self.lost_response_rate:
                return self._err(502, "BAD_GATEWAY", "Response lost")
        return resp

    def _route(self, method: str, path: str, params, body: dict) -> httpx.Response:
        if method == "GET" and path == "/v1/ndr":
            items = list(self.ndrs.values())
            if params.get("awb"):
                items = [n for n in items if n["awb"] == params["awb"]]
            if params.get("status"):
                items = [n for n in items if n.get("status", "open") == params["status"]]
            per = int(params.get("per_page", 50))
            page = int(params.get("page", 1))
            chunk = items[(page - 1) * per: page * per]
            nxt = page + 1 if page * per < len(items) else None
            return httpx.Response(200, json={"data": copy.deepcopy(chunk), "page": page, "per_page": per, "total": len(items), "next_page": nxt})
        m = re.fullmatch(r"/v1/pincodes/(\w+)", path)
        if m and method == "GET":
            pin = m.group(1)
            valid = bool(re.fullmatch(r"[1-9]\d{5}", pin))
            return httpx.Response(200, json={"pincode": pin, "valid": valid, "serviceable": valid and pin not in self.unserviceable})
        if method == "POST" and path == "/v1/webhooks":
            self.webhooks.append(body.get("url"))
            return httpx.Response(201, json={"ok": True, "url": body.get("url")})
        if method == "POST" and path == "/v1/sandbox/ndr":
            n = self.make_ndr(body.get("reason_code", "CUSTOMER_NOT_REACHABLE"), body.get("language"), body.get("customer_name") or "Test")
            return httpx.Response(201, json=n)
        m = re.fullmatch(r"/v1/shipments/([\w-]+)(?:/([\w-]+))?", path)
        if not m:
            return self._err(404, "NOT_FOUND", "No such route")
        awb, action = m.group(1), m.group(2)
        sh = self.shipments.get(awb)
        if not sh:
            return self._err(404, "NOT_FOUND", "No such shipment")
        if method == "GET" and not action:
            return httpx.Response(200, json=copy.deepcopy(sh))
        now = clock.iso()
        if action == "reattempt":
            try:
                d = date.fromisoformat(body.get("date", ""))
            except ValueError:
                return self._err(422, "BAD_DATE", "date must be YYYY-MM-DD")
            today = clock.today()
            if not (today <= d <= today + timedelta(days=3)):
                return self._err(422, "BAD_DATE", f"date must be between {today} and {today + timedelta(days=3)}")
            if d.weekday() == 6:
                return self._err(422, "SUNDAY", "No deliveries on Sunday")
            if body.get("slot") not in {"morning", "afternoon", "evening"}:
                return self._err(422, "BAD_SLOT", "slot must be morning, afternoon or evening")
            sh["status"] = "REATTEMPT_SCHEDULED"
            sh["next_attempt"] = {"date": body["date"], "slot": body["slot"]}
            sh["timeline"].append({"at": now, "event": "REATTEMPT_SCHEDULED", "detail": f"{body['date']} {body['slot']}: {body.get('note', '')}"})
        elif action == "address":
            pin = str(body.get("pincode", ""))
            if not re.fullmatch(r"\d{6}", pin):
                return self._err(422, "BAD_PINCODE", "pincode must be 6 digits")
            if pin in self.unserviceable or pin.startswith("0"):
                return self._err(422, "NOT_SERVICEABLE", "We do not deliver to this pincode")
            addr = {"line1": body.get("line1"), "landmark": body.get("landmark"), "city": body.get("city") or sh["address"].get("city"), "pincode": pin}
            sh["address"] = addr
            sh["timeline"].append({"at": now, "event": "ADDRESS_UPDATED", "detail": f"{addr['line1']}, {pin}"})
        elif action == "payment-mode":
            if body.get("mode") != "prepaid":
                return self._err(422, "BAD_MODE", "mode must be prepaid")
            sh["payment_mode"] = "PREPAID_PENDING"
            sh["payment_link"] = f"https://pay.dellivery.example/{awb}"
            sh["timeline"].append({"at": now, "event": "PAYMENT_LINK_SENT", "detail": sh["payment_link"]})
        elif action == "rto":
            sh["status"] = "RTO_CONFIRMED"
            sh["next_attempt"] = None
            sh["timeline"].append({"at": now, "event": "RTO_CONFIRMED", "detail": body.get("reason", "")})
        elif action == "opt-out":
            sh["opted_out"] = True
            sh["timeline"].append({"at": now, "event": "CUSTOMER_OPTED_OUT", "detail": ""})
        else:
            return self._err(404, "NOT_FOUND", "No such route")
        if awb in self.ndrs:
            self.ndrs[awb]["status"] = "closed"
        out = {k: copy.deepcopy(sh[k]) for k in ("awb", "status", "next_attempt", "address", "payment_mode", "payment_link", "opted_out")}
        return httpx.Response(200, json=out)
