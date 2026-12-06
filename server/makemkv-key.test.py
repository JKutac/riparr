#!/usr/bin/env python3
"""Which published beta key Riparr believes, and when it renews to it.

The three sources -- makemkv.com's buy page, the forum announcement and the backup
service -- are not updated together. In December 2026 the buy page kept showing the
previous key for days after the forum announced the new one; believing it because it
was asked first flagged the box's current key as stale, and renewed it back to the
older key whenever the buy page answered alone. The sources are stubbed here.

Run: python3 server/makemkv-key.test.py
"""
import datetime
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

_tmp = tempfile.mkdtemp(prefix="riparr-key-test-")
os.environ["RIPARR_DB"] = os.path.join(_tmp, "test.db")
os.environ["RIPARR_APPLIANCE"] = "0"

from riparr import db, makemkv as M  # noqa: E402

failures = []


def check(name, got, want):
    if got == want:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s: got %r, wanted %r" % (name, got, want))
        failures.append(name)


OLD = "T-" + "a" * 66
NEW = "T-" + "b" * 66
LATER = (datetime.date.today() + datetime.timedelta(days=50)).isoformat()
SOON = (datetime.date.today() + datetime.timedelta(days=5)).isoformat()

applied = []
M.apply_key = lambda key: applied.append(key) or (True, "ok")


def sources(buy=None, forum=None, api=None):
    """Stub the three lookups: each a key (with its date) or None for no answer."""
    def page(source, key_date, shop=False):
        def get():
            if key_date is None:
                return {"source": source, "error": "unreachable",
                        **({"shop_open": None} if shop else {})}
            key, date = key_date
            out = {"source": source, "key": key}
            if date:
                out["expires"] = date
            if shop:
                out["shop_open"] = False
            return out
        return get
    M._key_from_buy_page = page(M.BUY_URL, buy, shop=True)
    M._key_from_forum = page(M.FORUM_KEY_TOPIC, forum)
    M._key_from_api = page(M.AYRA_KEY_API, api)


def holding(key, expires=""):
    db.set("makemkv_key", key)
    db.set("makemkv_key_expires", expires)
    db.set("makemkv_key_stale", False)
    db.set("makemkv_key_renewal", None)
    applied.clear()


db.init()

print("The buy page lags behind the forum and the backup service")
holding(NEW, LATER)
sources(buy=(OLD, None), forum=(NEW, LATER), api=(NEW, LATER))
r = M.beta_key(force=True)
check("the key two sources give is believed", r["key"], NEW)
check("with their date", r["expires"], LATER)
check("the disagreement is still reported", r["sources_agree"], False)
check("the box's key is not called stale", db.get("makemkv_key_stale"), False)
check("its date is kept", db.get("makemkv_key_expires"), LATER)
check("and nothing is renewed", applied, [])

print("The buy page alone answers, with an older key")
holding(NEW, LATER)
sources(buy=(OLD, None), forum=None, api=None)
r = M.beta_key(force=True)
check("it is shown as what was found", r["key"], OLD)
check("but the current key is not swapped for it", applied, [])
check("nor called stale", db.get("makemkv_key_stale"), False)
check("and keeps its date", db.get("makemkv_key_expires"), LATER)

print("A genuinely new key, announced on every page")
holding(OLD, SOON)
sources(buy=(NEW, None), forum=(NEW, LATER), api=(NEW, LATER))
r = M.beta_key(force=True)
check("is believed", r["key"], NEW)
check("and renewed to", applied, [NEW])
check("with its date", db.get("makemkv_key_expires"), LATER)

print("A new key on the buy page before the forum has it")
holding(OLD, "")
sources(buy=(NEW, None), forum=None, api=None)
M.beta_key(force=True)
check("an undated key still replaces one of unknown date", applied, [NEW])

print("One source each way: the dated key wins the tie")
holding(NEW, LATER)
sources(buy=(OLD, None), forum=None, api=(NEW, LATER))
r = M.beta_key(force=True)
check("the dated key", r["key"], NEW)
check("nothing renewed", applied, [])

print("A purchased key is never touched")
holding("M-" + "c" * 66, "")
sources(buy=(NEW, None), forum=(NEW, LATER), api=(NEW, LATER))
M.beta_key(force=True)
check("not renewed", applied, [])

print()
if failures:
    print("%d failed: %s" % (len(failures), ", ".join(failures)))
    sys.exit(1)
print("All passed.")
