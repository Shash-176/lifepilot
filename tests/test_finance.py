"""Finance: statements, bank messages, one payment across feeds, budgets and insights."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.imports import ImportProblem, Record, decode, merchant_from, parse_amount, parse_sms, parse_statement, \
    parse_when
from lifepilot.ledger import PROJECTION_TABLES, Ledger
from lifepilot.router.rules import categorise
from lifepilot.scheduler import Scheduler

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 21, 15, 0, tzinfo=IST)

HDFC = """HDFC BANK Ltd.,,,,,,
Statement of account,,From : 01/12/26,To : 20/12/26,,,
Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance
18/12/26,UPI-SHARMA KIRANA-sharma.k@okaxis-UTIB0000123-434512345678-PAYMENT FROM PHONE,0000434512345678,18/12/26,240.00,,"10,760.00"
18/12/26,UPI-RAJU TEA-raju@ybl-YESB0000001-434512345679-UPI,0000434512345679,18/12/26,20.00,,"10,740.00"
19/12/26,POS 416021XXXXXX1234 NETFLIX COM,0000000000000000,19/12/26,649.00,,"10,091.00"
19/12/26,ATW-416021XXXXXX1234-ATM CASH WDL PUNE,0000000000001234,19/12/26,"2,000.00",,"8,091.00"
20/12/26,NEFT CR-ICIC0000001-ACME LTD-SALARY,ICICN12345,20/12/26,,"25,000.00","33,091.00"
,,,,,,
Opening Balance,,,,,,"11,000.00"
"""


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False), Ledger(":memory:"))


def total(lp, days=400):
    return lp.money.summary(NOW - timedelta(days=days), NOW + timedelta(days=2))["total_paise"]


def pay(lp, rupees, merchant, when, category=None):
    """A past payment, straight from a feed with exact times."""
    out = lp.finance.add(Record("debit", round(rupees * 100), when, False, merchant=merchant), source="sms", now=NOW)
    if category:
        t = lp.ledger.one("SELECT id FROM transactions ORDER BY id DESC LIMIT 1")
        lp.money.label(t["id"], category, NOW)
    return out


# ------------------------------------------------------------------ reading
@pytest.mark.parametrize("text,expected", [
    ("1,240.50", "1240.50"), ("₹ 240", "240"), ("(99.00)", "-99.00"), ("Rs.500", "500"), ("240.00 Dr", "240.00"),
    ("-75", "-75"), ("", None), ("N/A", None), ("12-12-26", None)])
def test_amounts(text, expected):
    got = parse_amount(text)
    assert (str(got) if got is not None else None) == expected


@pytest.mark.parametrize("text,day,clock", [
    ("20/12/2026", (2026, 12, 20), None), ("05-01-26 14:30:11", (2026, 1, 5), (14, 30)),
    ("20Dec26", (2026, 12, 20), None), ("20-DEC-2026", (2026, 12, 20), None),
    ("Dec 5, 2026 09:15 PM", (2026, 12, 5), (21, 15)), ("2026-12-20T12:05 am", (2026, 12, 20), (0, 5)),
    ("12/20/2026", (2026, 12, 20), None)])
def test_dates_are_day_first(text, day, clock):
    when, day_only = parse_when(text, IST)
    assert (when.year, when.month, when.day) == day and day_only is (clock is None)
    if clock:
        assert (when.hour, when.minute) == clock


@pytest.mark.parametrize("line,who", [
    ("UPI/DR/434512345678/SHARMA KIRANA/SBIN/sharma@ok/Payment", "Sharma Kirana"),
    ("UPI-SWIGGY-swiggy@axb-UTIB0000123-434512345678-PAY", "Swiggy"),
    ("UPI/434512345678/Payment from Ph/bigbasket@ybl/ICICI Bank", "Bigbasket"),
    ("UPI/P2M/434512345678/Zepto Marketplace/HDFC BANK", "Zepto Marketplace"),
    ("POS 416021XXXXXX1234 DECATHLON SPORTS", "Decathlon Sports"),
    ("ATM-CASH WITHDRAWAL/PUNE", "Cash withdrawal"), ("434512345678", None)])
def test_who_was_paid(line, who):
    assert merchant_from(line) == who


def test_statement_with_bank_header_and_footer():
    st = parse_statement(HDFC, IST, account="HDFC", now=NOW)
    assert [(r.direction, r.amount_paise, r.merchant) for r in st.records] == [
        ("debit", 24000, "Sharma Kirana"), ("debit", 2000, "Raju Tea"), ("debit", 64900, "Netflix Com"),
        ("debit", 200000, "Cash withdrawal"), ("credit", 2500000, "Acme Ltd")]
    assert [r.upi_ref for r in st.records] == ["434512345678", "434512345679", None, None, None]
    assert all(r.day_only for r in st.records) and st.skipped == 1


def test_other_statement_shapes():
    typed = "Date;Description;Amount;Type\n20 Dec 2026, 02:30 PM;Uber;150.00;Debit\n20 Dec 2026;Refund;50;Credit\n"
    a, b = parse_statement(typed, IST).records
    assert (a.direction, a.when.hour, a.day_only, b.direction) == ("debit", 14, False, "credit")
    signed = "Txn Date\tDetails\tAmount (INR)\n2026-12-01\tPetrol\t-500\n2026-12-02\tCashback\t20\n"
    assert [r.direction for r in parse_statement(signed, IST).records] == ["debit", "credit"]
    app = "Date,Paid to,Amount,Status\n01/12/2026,Asha,100,SUCCESS\n02/12/2026,Ravi,200,FAILED\n"
    st = parse_statement(app, IST)
    assert [r.merchant for r in st.records] == ["Asha"] and st.skipped == 1 and st.warnings


def test_files_that_are_not_csv_say_what_to_do():
    for data, word in ((b"%PDF-1.7", "PDF"), (b"PK\x03\x04", "Excel"), (b"\xd0\xcf\x11\xe0", "Excel")):
        with pytest.raises(ImportProblem, match=word):
            decode(data)
    with pytest.raises(ImportProblem, match="column"):
        parse_statement("hello\nworld\n", IST)


SMS = [
    # SBI
    ("Dear UPI user A/C X1234 debited by 240.0 on date 20Dec26 trf to SHARMA KIRANA Refno 434512345678. "
     "If not u? call 1800111109. -SBI", "debit", 24000, "Sharma Kirana", "434512345678", "1234"),
    # HDFC
    ("Sent Rs.380.00\nFrom HDFC Bank A/C *5678\nTo SWIGGY\nOn 20/12/26\nRef 434512345670\nNot You? Call 18002586161",
     "debit", 38000, "Swiggy", "434512345670", "5678"),
    # ICICI
    ("ICICI Bank Acct XX321 debited for Rs 1,240.00 on 20-Dec-26; RAJU TEA credited. UPI:434512345671. "
     "Call 18002662 for dispute.", "debit", 124000, "Raju Tea", "434512345671", "321"),
    # Axis
    ("INR 99.00 debited\nA/c no. XX4321\n20-12-26, 14:30:11\nUPI/P2M/434512345672/ZEPTO\nNot you? SMS BLOCKUPI",
     "debit", 9900, "Zepto", "434512345672", "4321"),
    # card
    ("Rs.649 spent on your Credit Card ending 9876 at NETFLIX on 20-12-26. Avl limit Rs.45,000", "debit", 64900,
     "Netflix", None, "9876"),
    # money in
    ("Credit Alert! Rs.500.00 credited to HDFC Bank A/c XX5678 on 20-12-26 from VPA asha@okaxis (UPI 434512345673)",
     "credit", 50000, "Asha", "434512345673", "5678"),
]


@pytest.mark.parametrize("text,direction,paise,who,ref,account", SMS)
def test_bank_messages(text, direction, paise, who, ref, account):
    r = parse_sms(text, datetime(2026, 12, 20, 14, 31, tzinfo=IST))
    assert (r.direction, r.amount_paise, r.merchant, r.upi_ref, r.account) == (direction, paise, who, ref, account)
    assert r.when.date().isoformat() == "2026-12-20" and not r.day_only


@pytest.mark.parametrize("text", [
    "123456 is your OTP for a transaction of Rs 500 at AMAZON on card XX1234",
    "Rs 649 will be debited from A/c XX1234 on 22-12-26 for NETFLIX autopay",
    "Your Credit Card XX9876 statement is ready. Total due Rs 5,000, payment due 05-01-27",
    "UPI txn of Rs 200 from A/c XX1234 failed. Ref 434512345678",
    "ASHA has requested Rs 300 from you on PhonePe. UPI Ref 434512345678",
    "Flat Rs 200 off! Get cashback credited instantly. Shop now",
    "Payment of Rs 5,000 received towards your Credit Card XX9876. Thank you",
    "See you at 5?"])
def test_messages_that_are_not_payments(text):
    assert parse_sms(text, NOW) is None


def test_short_shop_names_match_whole_words():
    assert categorise("", "Coca Cola Stall")[0] is None
    assert categorise("", "OLACABS")[0] == "transport" and categorise("", "Ola")[0] == "transport"
    assert categorise("", "Swiggy Instamart")[0] == "groceries" and categorise("", "SWIGGYLIMITED")[0] == "food"


# ------------------------------------------------------------------ one payment, many feeds
def test_preview_saves_nothing_and_importing_twice_counts_once(lp):
    events = lp.ledger.one("SELECT COUNT(*) AS n FROM events")["n"]
    pre = lp.finance.import_statement(HDFC, account="HDFC 1234", dry_run=True, now=NOW)
    assert (pre["new"], pre["income"], pre["spent_paise"], pre["import_id"]) == (4, 1, 290900, None)
    assert lp.ledger.one("SELECT COUNT(*) AS n FROM events")["n"] == events and total(lp) == 0
    first = lp.finance.import_statement(HDFC, account="HDFC 1234", now=NOW)
    again = lp.finance.import_statement(HDFC, account="HDFC 1234", now=NOW)
    assert first["new"] == 4 and (again["new"], again["duplicates"]) == (0, 5)
    assert total(lp) == 290900


def test_said_texted_and_on_the_statement_is_one_payment(lp):
    lp.capture("paid 240 at Sharma Kirana", now=datetime(2026, 12, 18, 21, 0, tzinfo=IST))
    sms = "A/C X1234 debited by 240.0 on date 18Dec26 trf to SHARMA KIRANA STORE Refno 434512345678 -SBI"
    assert lp.finance.add_sms(sms, datetime(2026, 12, 18, 18, 0, tzinfo=IST), now=NOW) == "duplicate"
    assert lp.ledger.one("SELECT upi_ref FROM transactions")["upi_ref"] == "434512345678"
    assert lp.finance.import_statement(HDFC, account="SBI 1234", now=NOW)["duplicates"] == 1
    assert total(lp) == 290900


def test_two_equal_payments_in_one_feed_are_two(lp):
    csv = "Date,Description,Debit,Credit\n20/12/2026,CHAI STALL,20,\n20/12/2026,CHAI STALL,20,\n"
    assert lp.finance.import_statement(csv, now=NOW)["new"] == 2
    assert lp.finance.import_statement(csv, now=NOW)["new"] == 0
    lp.capture("paid 20 at Chai Stall", now=NOW - timedelta(days=1))
    assert total(lp) == 4000


def test_an_unclear_match_is_counted_until_you_settle_it(lp):
    at = datetime(2026, 12, 20, 13, 0, tzinfo=IST)
    lp.capture("paid 300 at Anand Bhavan", now=at)
    r = Record("debit", 30000, at + timedelta(hours=1), False, merchant="A R Foods", upi_ref="434500000001")
    assert lp.finance.add(r, source="sms", now=NOW) == "maybe"
    assert total(lp) == 60000
    m = lp.finance.maybes()[0]
    assert (m["merchant"], m["other_merchant"]) == ("A R Foods", "Anand Bhavan")
    assert lp.commands.run("same_payment", {"txn_id": m["txn_id"], "same": True}, now=NOW).ok
    assert total(lp) == 30000 and lp.finance.maybes() == []
    assert lp.finance.add(r, source="statement:SBI", now=NOW) == "duplicate"      # the reference moved with it
    assert not lp.finance.to_label()[0]["merchant"] == "A R Foods"


def test_money_between_your_own_accounts_is_not_spending(lp):
    at = datetime(2026, 12, 20, 13, 0, tzinfo=IST)
    out = Record("debit", 500000, at, False, merchant="Self", upi_ref="434500000009", account="1234")
    back = Record("credit", 500000, at, False, upi_ref="434500000009", account="5678")
    assert lp.finance.add(out, source="sms", now=NOW) == "new"
    assert lp.finance.add(back, source="sms", now=NOW) == "own"
    assert total(lp) == 0 and lp.finance.overview(NOW)["income_paise"] == 0


def test_undo_keeps_what_another_feed_reported(lp):
    iid = lp.finance.import_statement(HDFC, account="HDFC 1234", now=NOW)["import_id"]
    sms = "A/C X1234 debited by 20.0 on date 18Dec26 trf to RAJU TEA Refno 434512345679 -SBI"
    assert lp.finance.add_sms(sms, datetime(2026, 12, 18, 9, 0, tzinfo=IST), now=NOW) == "duplicate"
    assert lp.finance.undo_import(iid, NOW) == 3
    assert total(lp) == 2000
    with pytest.raises(ValueError):
        lp.finance.undo_import(iid, NOW)
    assert lp.finance.import_statement(HDFC, account="HDFC 1234", now=NOW)["new"] == 3


def test_a_failed_import_leaves_nothing(lp, monkeypatch):
    real, calls = lp.finance.add, []

    def breaks(*a, **k):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("disk full")
        return real(*a, **k)

    monkeypatch.setattr(lp.finance, "add", breaks)
    with pytest.raises(RuntimeError):
        lp.finance.import_statement(HDFC, now=NOW)
    assert total(lp) == 0 and lp.finance.overview(NOW)["imports"] == []
    lp.ledger.record("note.captured", "user", {"text": "still works"}, ts=NOW)


def test_views_rebuild_exactly(lp):
    lp.capture("paid 300 at Anand Bhavan", now=NOW - timedelta(days=1))
    iid = lp.finance.import_statement(HDFC, account="HDFC", now=NOW)["import_id"]
    lp.finance.add(Record("debit", 30000, NOW - timedelta(days=1), False, merchant="A R Foods"), source="sms", now=NOW)
    lp.finance.same_payment(lp.finance.maybes()[0]["txn_id"], True, NOW)
    lp.finance.set_budget("food", 400000, NOW)
    lp.finance.undo_import(iid, NOW)
    lp.finance.import_statement(HDFC, account="HDFC", now=NOW)

    def dump():
        return {t: [tuple(r) for r in lp.ledger.query(f"SELECT * FROM {t}")] for t in PROJECTION_TABLES
                if t != "messages_fts"}
    before = dump()
    lp.ledger.rebuild()
    assert dump() == before


# ------------------------------------------------------------------ budgets
def test_budget_alerts_once_at_each_level(lp):
    beat = Scheduler(lp)

    def money(now):
        return [n for n in beat.due(now) if n.kind == "money"]

    assert "₹1,000 a month" in lp.commands.run("set_budget", {"category": "food", "amount_rupees": 1000}, now=NOW).message
    pay(lp, 700, "Swiggy", NOW - timedelta(hours=5))
    assert money(NOW) == []
    pay(lp, 150, "Zomato", NOW - timedelta(hours=4))
    (n,) = money(NOW)
    assert "85% of your food budget" in n.text and "₹150 is left for the last 11 days of the month" in n.text and n.rung == "chime"
    assert money(NOW + timedelta(minutes=1)) == []
    pay(lp, 400, "Swiggy", NOW - timedelta(hours=3))
    night = NOW.replace(hour=23, minute=30)
    assert money(night) == []                                  # quiet hours
    (n,) = money(NOW + timedelta(days=1))
    assert "₹250 over your food budget" in n.text and n.rung == "banner"
    assert money(NOW + timedelta(days=1, minutes=1)) == []
    lp.commands.run("set_budget", {"category": "food", "amount_rupees": 1500}, now=NOW)
    assert "83%" in money(NOW + timedelta(days=1, minutes=2))[0].text
    assert lp.commands.run("clear_budget", {"category": "food"}, now=NOW).ok and lp.finance.budgets(NOW) == []


def test_excluded_payments_do_not_count(lp):
    pay(lp, 900, "Arjun", NOW - timedelta(hours=2))
    t = lp.ledger.one("SELECT id FROM transactions")["id"]
    lp.commands.run("exclude_payment", {"txn_id": t, "reason": "lent"}, now=NOW)
    assert total(lp) == 0 and lp.finance.to_label() == []
    lp.commands.run("exclude_payment", {"txn_id": t, "count": True}, now=NOW)
    assert total(lp) == 90000


# ------------------------------------------------------------------ insights
def test_recurring_payments(lp):
    for m, amount in ((9, 499), (10, 499), (11, 649)):
        pay(lp, amount, "Netflix", datetime(2026, m, 22, 10, 0, tzinfo=IST))
    for m in (6, 7, 8):
        pay(lp, 299, "Old Gym", datetime(2026, m, 5, 10, 0, tzinfo=IST))          # stopped
    for d in (1, 4, 5, 13, 19):
        pay(lp, 120, "Raju Tea", datetime(2026, 12, d, 10, 0, tzinfo=IST))        # often, but no rhythm
    (r,) = lp.finance.recurring(NOW)
    assert (r.merchant, r.every, r.amount_paise, r.previous_paise) == ("Netflix", "monthly", 64900, 49900)
    assert r.next.date().isoformat() == "2026-12-22"
    assert "Netflix" in lp.finance.brief_lines(NOW)[0]
    assert "Netflix ₹649 monthly, next around 22 Dec" in lp.commands.run("recurring_payments", {}, now=NOW).message


def test_insights_compare_and_point_out_what_stands_out(lp):
    for d in (2, 5, 9, 12):
        pay(lp, 200, "Swiggy", datetime(2026, 11, d, 20, 0, tzinfo=IST))
    pay(lp, 5000, "Swiggy", datetime(2026, 11, 28, 20, 0, tzinfo=IST))            # after the 21st: not compared
    pay(lp, 1600, "Swiggy", datetime(2026, 12, 10, 20, 0, tzinfo=IST))
    for d in range(1, 7):
        pay(lp, 60, "Raju Tea", datetime(2026, 12, d, 17, 0, tzinfo=IST))
    at = datetime(2026, 12, 15, 11, 0, tzinfo=IST)
    pay(lp, 450, "Metro Card", at)
    pay(lp, 450, "Metro Card", at + timedelta(minutes=4))
    c = lp.finance.compare(NOW)
    assert (c["last_paise"], c["spent_paise"], c["rise_category"]) == (80000, 286000, "food")
    text = "\n".join(lp.finance.insights(NOW))
    assert "258% more than by this point last month" in text
    assert "8 times your usual at Swiggy" in text
    assert "₹450 to Metro Card stands out: the same amount went to Metro Card twice" in text
    assert "6 small payments to Raju Tea add up to ₹360" in text
    assert "₹2,860 spent this month" in lp.commands.run("money_insights", {}, now=NOW).message


def test_labelling_one_covers_the_rest(lp):
    for d in (1, 2, 3):
        pay(lp, 100, "Gupta Stores", datetime(2026, 12, d, 17, 0, tzinfo=IST))
    (g,) = lp.finance.to_label()
    assert (g["count"], g["total_paise"]) == (3, 30000)
    lp.commands.run("label_payment", {"txn_id": g["txn_id"], "category": "groceries"}, now=NOW)
    assert lp.finance.to_label() == []
    assert lp.finance.overview(NOW)["by_category"] == {"groceries": 30000}


# ------------------------------------------------------------------ API
def test_finance_api(lp):
    from fastapi.testclient import TestClient

    from lifepilot.server import build_api
    with TestClient(build_api(lp, token="t", heartbeat_s=None)) as c:
        assert "Money" in c.get("/money").text
        assert c.get("/v1/finance").status_code == 401
        c.headers["Authorization"] = "Bearer t"
        now = lp.now()
        csv = f"Date,Description,Debit,Credit\n{now:%d/%m/%Y},UPI/DR/434512345678/SWIGGY/UTIB/x@y/p,120,\n"
        pre = c.post("/v1/finance/import", json={"text": csv, "dry_run": True}).json()
        assert pre["new"] == 1 and c.get("/v1/finance").json()["count"] == 0
        done = c.post("/v1/finance/import", json={"text": csv, "name": "dec.csv", "account": "SBI"}).json()
        o = c.get("/v1/finance").json()
        assert o["total_paise"] == 12000 and sum(o["days"]) == 12000 and o["imports"][0]["payments"] == 1
        assert c.get("/v1/finance/payments?category=food").json()[0]["merchant"] == "Swiggy"
        r = c.post("/v1/finance/sms", json={"messages": [
            {"text": "Sent Rs.55.00\nFrom HDFC Bank A/C *5678\nTo RAJU TEA\nRef 434512345111"},
            {"text": "Your OTP is 123456"}]}).json()
        assert r["results"] == ["new", "ignored"]
        assert "OTP" not in str([dict(e) for e in lp.ledger.query("SELECT payload FROM events")])
        assert c.delete(f"/v1/finance/import/{done['import_id']}").json() == {"removed": 1}
        assert c.delete(f"/v1/finance/import/{done['import_id']}").status_code == 404
        assert "PDF" not in c.post("/v1/finance/import", json={"text": "hello"}).json()["detail"]
        assert c.get("/v1/finance?month=soon").status_code == 422
        assert c.get("/v1/finance?month=2026-02").json()["current"] is (now.strftime("%Y-%m") == "2026-02")


def test_a_bank_message_sent_twice_counts_once(lp):
    card = "Rs 250.00 spent on HDFC Bank Card XX1234 at SWIGGY on 2026-12-20:13:05:11"
    at = datetime(2026, 12, 20, 13, 5, 40, tzinfo=IST)
    assert lp.finance.add_sms(card, at, now=NOW) == "new"
    assert lp.finance.add_sms(card, at.astimezone(ZoneInfo("UTC")), now=NOW) == "duplicate"     # a retry
    assert lp.finance.add_sms(card, at + timedelta(minutes=4), now=NOW) in ("new", "maybe")     # a second spend
    pay_in = "Credit Alert! Rs.500.00 credited to HDFC Bank A/c XX5678 on 20-12-26 from VPA asha@okaxis"
    assert lp.finance.add_sms(pay_in, at, now=NOW) == "income"
    assert lp.finance.add_sms(pay_in, at, now=NOW) == "duplicate"
