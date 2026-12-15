"""Unit tests for the money math: reports, profits, cash-in-hand, the
Thursday–Sunday cycle, and end-of-day.

Each test gets a fresh SQLite file and a frozen "now" so the weekly-cycle
logic is deterministic. The fixture data (all December 2026 unless noted):

  Menu      Noodles  price 10 cost 4      Rice  price 8 cost 3
  Orders    Thu 10th   2 Noodles           -> rev 20, cost 8   (in cycle)
            Sat 12th   1 Rice + 1 Noodles  -> rev 18, cost 7   (in cycle)
            Tue  8th   3 Rice              -> rev 24, cost 9   (outside cycle)
            Sat Nov 28 1 Noodles           -> rev 10, cost 4   (previous month)
  Purchases Fri 11th   veg 15   (in cycle)    Tue 8th  oil 50 (outside)
  Payouts   Sat 12th   wage 12  (in cycle)    Wed 9th  gas 5  (outside)
  Weekly start float: 400 (schema default)
"""

import os
import sys
from datetime import datetime as _real_datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import db.connection
import db.finance
import db.reports
from db.schema import init_db
from db.menu import add_menu_category, add_menu_item
from db.orders import create_order
from db.purchases import add_purchase_category, add_purchase_item
from db.expenses import add_expense
from db.finance import (
    compute_cash_in_hand, update_cash_in_hand, get_weekly_cycle_data,
    get_end_of_day_report, get_finance_summary,
)
from db.reports import (
    get_daily_report, get_weekly_report, get_monthly_report,
    get_profits_data, get_cost_analysis,
)

SATURDAY = _real_datetime(2026, 12, 12, 15, 0, 0)
MONDAY_AFTER = _real_datetime(2026, 12, 14, 9, 0, 0)


def _freeze(monkeypatch, moment):
    class FrozenDatetime(_real_datetime):
        @classmethod
        def now(cls, tz=None):
            return moment

    for module in (db.finance, db.reports):
        monkeypatch.setattr(module, 'datetime', FrozenDatetime)


@pytest.fixture
def ledger(monkeypatch, tmp_path):
    monkeypatch.setattr(db.connection, 'DB_PATH', str(tmp_path / 'test.db'))
    _freeze(monkeypatch, SATURDAY)
    init_db()

    cat = add_menu_category('Mains')
    noodles = add_menu_item(cat, 'Noodles', 10, 4)
    rice = add_menu_item(cat, 'Rice', 8, 3)

    def order(day, *lines):
        create_order('dine-in', None, None, None,
                     [{'menu_item_id': mid, 'quantity': q} for mid, q in lines],
                     order_date=day)

    order('2026-12-10', (noodles, 2))
    order('2026-12-12', (rice, 1), (noodles, 1))
    order('2026-12-08', (rice, 3))
    order('2026-11-28', (noodles, 1))

    veg = add_purchase_category('Veg')
    add_purchase_item(veg, 'Cabbage', 5, 'kg', 15, purchase_date='2026-12-11')
    add_purchase_item(veg, 'Oil', 2, 'L', 50, purchase_date='2026-12-08')

    add_expense('Wage', 12, expense_date='2026-12-12')
    add_expense('Gas', 5, expense_date='2026-12-09')
    return {'noodles': noodles, 'rice': rice}


# --- Reports -----------------------------------------------------------------

def test_daily_report(ledger):
    r = get_daily_report('2026-12-12')
    assert (r['revenue'], r['expenses'], r['profit'], r['orders']) == (18, 7, 11, 1)
    assert {i['name']: i['qty'] for i in r['items']} == {'Rice': 1, 'Noodles': 1}


def test_daily_report_empty_day(ledger):
    r = get_daily_report('2026-12-01')
    assert (r['revenue'], r['profit'], r['orders'], r['items']) == (0, 0, 0, [])


def test_weekly_report_explicit_range(ledger):
    r = get_weekly_report('2026-12-07', '2026-12-13')
    assert (r['revenue'], r['expenses'], r['profit'], r['orders']) == (62, 24, 38, 3)
    assert len(r['daily']) == 7
    assert sum(d['revenue'] for d in r['daily']) == 62


def test_weekly_report_defaults_to_current_mon_to_sun(ledger):
    r = get_weekly_report()
    assert r['daily'][0]['date'] == '2026-12-07'
    assert r['daily'][-1]['date'] == '2026-12-13'
    assert r['revenue'] == 62


def test_monthly_report_splits_months(ledger):
    dec = get_monthly_report('2026-12')
    nov = get_monthly_report('2026-11')
    assert (dec['revenue'], dec['expenses'], dec['orders']) == (62, 24, 3)
    assert (nov['revenue'], nov['orders']) == (10, 1)
    assert sum(w['revenue'] for w in dec['weekly']) == 62


def test_monthly_report_december_rolls_into_next_year(ledger):
    # month == 12 takes a separate branch for the end date
    assert get_monthly_report('2026-12')['weekly'][-1]['week'] == 'Week 5'


def test_profits_by_item_sorted_by_profit(ledger):
    p = get_profits_data()
    assert (p['totalRevenue'], p['totalCost'], p['totalProfit']) == (72, 28, 44)
    assert p['profitMargin'] == round(44 / 72 * 100, 1)
    assert [i['name'] for i in p['byProduct']] == ['Noodles', 'Rice']
    assert p['byProduct'][0] == {'name': 'Noodles', 'revenue': 40, 'cost': 16,
                                 'profit': 24, 'margin': 60.0}


def test_price_is_locked_at_time_of_sale(ledger):
    from db.menu import update_menu_item
    update_menu_item(ledger['noodles'], price=99, cost=1)
    assert get_profits_data()['totalRevenue'] == 72


def test_cost_analysis(ledger):
    c = get_cost_analysis()
    assert (c['totalCost'], c['itemCount'], c['avgCostPerItem']) == (65, 2, 32.5)
    assert c['byCategory'][0]['name'] == 'Veg'


# --- Cash and the Thursday–Sunday cycle --------------------------------------

def test_cash_in_hand_counts_only_this_cycle(ledger):
    # 400 start + 38 cycle revenue - 15 purchases - 12 payouts.
    # The Tuesday order, Tuesday purchase and Wednesday payout are ignored.
    assert compute_cash_in_hand() == 411


def test_cash_on_monday_still_shows_the_cycle_just_ended(ledger, monkeypatch):
    _freeze(monkeypatch, MONDAY_AFTER)
    assert compute_cash_in_hand() == 411
    assert get_weekly_cycle_data()['cycleStart'] == '2026-12-10'


def test_editing_cash_sets_the_starting_float_not_the_total(ledger):
    # Pins current behaviour (see README): the Finance tab edits the weekly
    # start amount, and the cycle's net is added on top of it.
    update_cash_in_hand(500)
    assert compute_cash_in_hand() == 511


def test_weekly_cycle_breakdown(ledger):
    w = get_weekly_cycle_data()
    assert (w['cycleStart'], w['cycleEnd']) == ('2026-12-10', '2026-12-13')
    assert (w['cycleRevenue'], w['cycleCost']) == (38, 15)
    assert (w['cyclePurchases'], w['cyclePayouts'], w['cycleSpent']) == (15, 12, 27)
    assert (w['cycleNet'], w['projectedEnd'], w['excess']) == (11, 411, 11)
    assert w['cashInHand'] == 411
    assert [d['dayName'] for d in w['daily']] == ['Thursday', 'Friday', 'Saturday', 'Sunday']
    assert [d['revenue'] for d in w['daily']] == [20, 0, 18, 0]
    assert [d['net'] for d in w['daily']] == [20, -15, 6, 0]


def test_excess_is_never_negative(ledger):
    add_expense('Rent', 1000, expense_date='2026-12-13')
    w = get_weekly_cycle_data()
    assert w['cycleNet'] < 0
    assert w['excess'] == 0


def test_end_of_day(ledger):
    e = get_end_of_day_report('2026-12-12')
    assert (e['revenue'], e['costOfGoods'], e['purchases'], e['payouts']) == (18, 7, 0, 12)
    assert e['profit'] == 18 - 7 - 12
    assert e['netCash'] == 18 - 0 - 12
    assert e['dayName'] == 'Saturday'


def test_finance_summary_totals(ledger):
    s = get_finance_summary()
    assert (s['totalRevenue'], s['costOfGoods']) == (72, 28)
    assert (s['totalPurchases'], s['totalExpenses'], s['totalSpent']) == (65, 17, 82)
    assert s['profit'] == 72 - 28 - 17
    assert s['totalOrders'] == 4
    assert s['cashInHand'] == 411
    dates = [t['date'] for t in s['transactions']]
    assert dates == sorted(dates, reverse=True)
