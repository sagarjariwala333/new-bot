"""
browser_edit_flow_check.py - OPTIONAL real-browser check of the Edit workflow (2026-12-12; Playwright + Chromium).
Workflow only - nothing about trading. Backend = the REAL store and plan routes; no exchange calls. Run:
    python tests/browser_edit_flow_check.py
Checks:
  1. Edit with NO changed value: "Apply changes" is hidden and nothing is sent to the server.
  2. Edit with a changed value: "Apply changes" shows and exactly one save is sent.
  3. "Edit the full plan" opens the Strategy Hub with the account + pair chosen and the saved plan loaded.
  4. A saved plan that cannot be read shows a red error (never "No plan saved") and Save is blocked.
  5. After the read works again the plan loads and Save is allowed again.
"""
import asyncio, json, os, shutil, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TEST_DATA_DIR = Path("/tmp/hub_bot_browser_edit_flow")
os.environ.setdefault("DASHBOARD_USERNAME", "admin")
os.environ.setdefault("DASHBOARD_PASSWORD", "testpass123")
os.environ["DATA_DIR"] = str(TEST_DATA_DIR)
shutil.rmtree(TEST_DATA_DIR, ignore_errors=True)
TEST_DATA_DIR.mkdir(parents=True, exist_ok=True)

import tests._aiohttp_stub  # noqa
import tests._pydantic_stub  # noqa
import tests._fastapi_stub  # noqa
import app.store as store_module
import app.okx_store as okx_store_module
import app.api as api
import app.api.okx as okx_api
from tests import _test_values as tv

DASHBOARD = Path(__file__).resolve().parent.parent / "app" / "static" / "dashboard.html"
store_module.ACCOUNTS_FILE = TEST_DATA_DIR / "accounts.json"
okx_store_module.OKX_ACCOUNTS_FILE = TEST_DATA_DIR / "okx_accounts.json"
store = store_module.Store(); okx_store = okx_store_module.OKXStore()
api.store = store; okx_api.okx_store = okx_store


class _Mgr:
    def get(self, *a): return None
    async def restart(self, *a): pass


api.manager = _Mgr()
acc = store.create_account("Test", "k", "s", True)
store.add_pair(acc.id, tv.hub_pair_config("TESTUSDT"))
okx_store.create_account("Demo", "k", "s", "p", demo=True)

PAIR_PUTS = []        # every save the dashboard sent to the pair (small Edit box)
FAIL_PLAN = []        # while this list is not empty, GET plan answers 500


def route(method, path, payload):
    try:
        if path == "/api/auth/status": return 200, {"ok": True}
        if path == "/api/accounts": return 200, api.list_accounts()
        if path == "/api/okx/accounts": return 200, okx_api.list_okx_accounts()
        if path in ("/api/status", "/api/okx/status"): return 200, {"instances": [], "startup_failures": {}}
        if path == "/healthz": return 200, {"status": "ok", "singleton_lock_conflict": None}
        if path == "/api/default-settings": return 200, api.get_default_settings()
        base = f"/api/accounts/{acc.id}/pairs/TESTUSDT"
        if path == base + "/plan" and method == "GET":
            if FAIL_PLAN: return 500, {"detail": "server error (test)"}
            return 200, asyncio.run(api.get_pair_plan(acc.id, "TESTUSDT"))
        if path == base and method == "PUT":
            PAIR_PUTS.append(payload); return 200, {}
        return 404, {"detail": f"unhandled {method} {path}"}
    except Exception as e:
        return getattr(e, "status_code", 500), {"detail": getattr(e, "detail", str(e))}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _go(self, method):
        if self.path == "/" and method == "GET":
            raw, code, ct = DASHBOARD.read_bytes(), 200, "text/html; charset=utf-8"
        else:
            n = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(n) or b"{}") if n else {}
            code, body = route(method, self.path.split("?")[0], payload)
            raw, ct = json.dumps(body).encode(), "application/json"
        self.send_response(code); self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_GET(self): self._go("GET")
    def do_PUT(self): self._go("PUT")
    def do_POST(self): self._go("POST")


def main():
    from playwright.sync_api import sync_playwright
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/"
    res = []

    def check(n, c, d=""):
        res.append(bool(c)); print(("PASS " if c else "FAIL ") + n + (f"  [{d}]" if d and not c else ""))

    with sync_playwright() as p:
        b = p.chromium.launch(); page = b.new_page(viewport={"width": 420, "height": 900})
        errors = []; page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(base); page.wait_for_timeout(900)
        page.evaluate("async () => { await loadAccounts(); selectedAccountId = accounts[0].id; }")

        # ---- 1. Edit with nothing changed
        page.evaluate("() => openEditPair('TESTUSDT')"); page.wait_for_timeout(200)
        check("the small Edit box shows the 'Edit the full plan' button", page.is_visible("#pair-open-hub"))
        page.click("#pair-lock-banner button"); page.wait_for_timeout(100)        # Unlock to Edit
        page.click("#pair-save"); page.wait_for_timeout(200)
        check("nothing changed: the confirm box says so", "No fields were actually changed" in page.inner_text("#pair-confirm-diff"))
        check("nothing changed: 'Apply changes' is hidden", not page.is_visible("#pair-confirm-apply-btn"))
        page.click("#dlg-pair-confirm button.ghost"); page.wait_for_timeout(100)    # Cancel
        check("nothing changed: nothing was sent to the server", len(PAIR_PUTS) == 0, str(PAIR_PUTS))

        # ---- 2. Edit with a changed value
        cur = page.eval_on_selector("#f_timeframe", "e => e.value")
        other = [o for o in page.eval_on_selector_all("#f_timeframe option", "os => os.map(o => o.value)") if o != cur][0]
        page.select_option("#f_timeframe", other); page.wait_for_timeout(80)
        page.click("#pair-save"); page.wait_for_timeout(200)
        check("a change: the diff shows it", "timeframe" in page.inner_text("#pair-confirm-diff").lower(), page.inner_text("#pair-confirm-diff"))
        check("a change: 'Apply changes' is visible", page.is_visible("#pair-confirm-apply-btn"))
        page.click("#pair-confirm-apply-btn"); page.wait_for_timeout(400)
        check("a change: exactly one save was sent", len(PAIR_PUTS) == 1, str(len(PAIR_PUTS)))
        check("a change: the new timeframe was sent", PAIR_PUTS and PAIR_PUTS[0].get("timeframe") == other, str(PAIR_PUTS[:1]))

        # ---- 3. Edit the full plan: one tap into the Strategy Hub, pair chosen, plan loaded
        page.evaluate("() => openEditPair('TESTUSDT')"); page.wait_for_timeout(200)
        page.click("#pair-open-hub"); page.wait_for_timeout(1200)
        check("the Strategy Hub tab is open", page.is_visible("#tabpage-hub"))
        check("the account is already chosen", page.eval_on_selector("#hub-acct-select", "e => e.value") == "binance::" + acc.id)
        check("the pair is already chosen", page.eval_on_selector("#hub-pair-select", "e => e.value") == "TESTUSDT")
        check("the saved plan is loaded (state line)", page.inner_text("#hub-state").startswith("Saved plan:"), page.inner_text("#hub-state"))
        check("the small Edit box is closed", not page.is_visible("#dlg-pair"))

        # ---- 4. A plan that cannot be read is an ERROR, never "No plan saved"
        FAIL_PLAN.append(1)
        page.select_option("#hub-pair-select", ""); page.wait_for_timeout(100)
        page.select_option("#hub-pair-select", "TESTUSDT"); page.wait_for_timeout(3500)     # 3 tries, 0.7 s apart
        st = page.inner_text("#hub-state")
        check("unreadable plan: the red error shows", "Could not read the saved plan" in st, st)
        check("unreadable plan: it does NOT say 'No plan saved'", "No plan saved" not in st, st)
        page.click("#hub-save-btn"); page.wait_for_timeout(200)
        check("unreadable plan: Save is blocked with a clear message", "could not be read" in page.inner_text("#hub-msg"), page.inner_text("#hub-msg"))

        # ---- 5. Read works again: loads, Save no longer blocked by the read error
        FAIL_PLAN.clear()
        page.select_option("#hub-pair-select", ""); page.wait_for_timeout(100)
        page.select_option("#hub-pair-select", "TESTUSDT"); page.wait_for_timeout(900)
        check("read works again: the plan loads", page.inner_text("#hub-state").startswith("Saved plan:"), page.inner_text("#hub-state"))
        check("read works again: the read-error flag is cleared", page.evaluate("() => hubPlanLoadFailed") is False)
        page.evaluate("() => { document.getElementById('hub-msg').textContent = ''; }")   # clear the old (hidden) text first
        page.click("#hub-save-btn"); page.wait_for_timeout(200)
        check("read works again: Save is no longer blocked by the read error", "could not be read" not in page.inner_text("#hub-msg"), page.inner_text("#hub-msg"))

        # ---- 6. The card's Edit icon: ask first (nothing opens before the answer)
        page.evaluate("() => document.querySelectorAll('dialog[open]').forEach(d => d.close())")
        page.evaluate(f"() => askEditPlan('binance', '{acc.id}', 'TESTUSDT')"); page.wait_for_timeout(600)
        check("Edit asks first: the pop-up is open", page.is_visible("#dlg-edit-open"))
        check("Edit asks first: it names the pair and account", "TESTUSDT" in page.inner_text("#edit-open-title") and "Binance" in page.inner_text("#edit-open-text") and "Test" in page.inner_text("#edit-open-text"), page.inner_text("#edit-open-text"))
        check("Edit asks first: it says nothing changes until you save", "Nothing changes" in page.inner_text("#dlg-edit-open"))
        page.click("#dlg-edit-open button.ghost:has-text('Cancel')"); page.wait_for_timeout(150)
        check("Cancel: the pop-up closes", not page.is_visible("#dlg-edit-open"))
        # the quick box is still reachable from the pop-up
        page.evaluate(f"() => askEditPlan('binance', '{acc.id}', 'TESTUSDT')"); page.wait_for_timeout(500)
        page.click("#edit-open-quick"); page.wait_for_timeout(250)
        check("Quick box: the old small box opens from the pop-up", page.is_visible("#dlg-pair") and not page.is_visible("#dlg-edit-open"))
        page.evaluate("() => document.getElementById('dlg-pair').close()")

        # ---- 7. Open all settings -> Strategy Hub with the pair and the running plan
        page.select_option("#hub-pair-select", ""); page.wait_for_timeout(100)
        page.evaluate(f"() => askEditPlan('binance', '{acc.id}', 'TESTUSDT')"); page.wait_for_timeout(500)
        page.click("#edit-open-go"); page.wait_for_timeout(1500)
        check("Open all settings: the Hub tab shows", page.is_visible("#tabpage-hub"))
        check("Open all settings: account + pair chosen, plan loaded",
              page.eval_on_selector("#hub-pair-select", "e => e.value") == "TESTUSDT" and page.inner_text("#hub-state").startswith("Saved plan:"), page.inner_text("#hub-state"))

        # ---- 8. Review (the second confirmation) lists what you changed
        page.evaluate("() => { hubKey && 0; }")
        page.click("#hub-save-btn"); page.wait_for_timeout(500)
        shown = page.is_visible("#dlg-hub-review")
        check("Save opens the Review pop-up", shown, page.inner_text("#hub-msg"))
        if shown:
            body = page.inner_text("#hub-review-body")
            check("Review, no change: it says nothing changed", "Nothing. This is the same as the running plan." in body, body[:300])
            check("Review: the whole plan is still listed", "The whole plan after saving" in body)
            page.click("#dlg-hub-review button.ghost:has-text('Cancel')"); page.wait_for_timeout(150)
        page.evaluate("() => { const e = document.getElementById('hub_entry_wait'); e.value = '2'; e.dispatchEvent(new Event('change', {bubbles: true})); e.dispatchEvent(new Event('input', {bubbles: true})); }")
        page.wait_for_timeout(200)
        page.evaluate("() => document.querySelectorAll('dialog[open]').forEach(d => d.close())")
        page.wait_for_timeout(200)
        page.click("#hub-save-btn"); page.wait_for_timeout(500)
        shown = page.is_visible("#dlg-hub-review")
        check("Save opens the Review pop-up after a change", shown, page.inner_text("#hub-msg"))
        if shown:
            body = page.inner_text("#hub-review-body")
            check("Review, with a change: 'What you changed' lists was and now", "What you changed" in body and "was:" in body and "now:" in body, body[:400])
            check("Review, with a change: it names the Entry wait", "wait" in body.lower().split("the whole plan after saving")[0], body[:400])
            page.click("#dlg-hub-review button.ghost:has-text('Cancel')"); page.wait_for_timeout(150)
        check("nothing was saved by opening or cancelling", len(PAIR_PUTS) == 1, str(len(PAIR_PUTS)))

        check("no JavaScript errors", not errors, "; ".join(errors[:3]))
        b.close()
    n = sum(res)
    print(f"\n{n} passed, {len(res) - n} failed")
    sys.exit(0 if n == len(res) else 1)


if __name__ == "__main__":
    main()
