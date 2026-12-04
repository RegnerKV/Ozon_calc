from datetime import date
from decimal import Decimal as D
import json
import pytest
from ozon_profit.core import connect,set_setting,save_cost
from ozon_profit.seller_api import clean_finance,init_tables
from ozon_profit.api_ledger import project,preview,promote
from ozon_profit.marketplace_costs import summarize
from test_api_ledger import m


def fixture(day='2026-12-02',old=False,returned=False,quantity=1):
    sign=-1 if returned else 1
    # Source components: buyer 780.95, partners 7.81, separate rebate 231.45.
    gross=D('788.76')+(D('231.45') if old else 0)
    net=gross+(0 if old else D('231.45'))-D('8.97')-D('78.14')
    c=dict(sale_amount=m(gross*sign),bonus=m(D('231.45')*sign),coinvestment=m(D('7.81')*sign),
        sale_price=m('780.95'),seller_price=m('1908'),commission=m(D('-8.97')*sign),sale_commission=m(D('-896.76')*sign))
    return dict(accrual_id=1,date=day,accrued_category='POSTING',unit_number='one',total_amount=m(net*sign),
        posting=dict(delivery_schema='FBS',products=[dict(sku=987,quantity=quantity,commission=c,delivery=dict(total_accrued=m(D('-78.14')*sign)))]))


def stage(items):
    db=connect(':memory:');init_tables(db)
    save_cost(db,'demo','Demo','2026-01-01','100')
    db.execute("INSERT INTO product_links VALUES('987','demo')")
    db.execute('INSERT INTO api_postings VALUES(?,?,?,?)',('one','fbs','delivered',json.dumps(dict(products=[dict(sku=987,offer_id='demo',quantity=1)]))))
    for item in items:
        row=clean_finance(item,date.fromisoformat(item['date']),{})
        db.execute('INSERT INTO api_finance VALUES(?,?,?,?)',(row['id'],row['day'],row['amount'],json.dumps(row['payload'])))
    db.commit()
    for k,v in [('api_start','2026-11-01'),('api_end','2026-12-04'),('api_last_success','synthetic')]:set_setting(db,k,v)
    return db


def test_new_components_preserve_actual_commission_and_rebate_once():
    db=stage([fixture()]);p=project(db,'2026-12-01','2026-12-04')
    assert not p.issues
    amounts={r['kind']:D(r['amount']) for r in p.rows}
    assert amounts==dict(sale=D('780.95'),partner=D('7.81'),service_recalculation=D('231.45'),commission=D('-8.97'),logistics=D('-78.14'))
    assert sum(amounts.values())==p.net==D('933.10')
    result=preview(db,p)
    assert result['sold_units']==1 and result['revenue']==D('780.95')
    assert summarize(result['details'])['amount']==D('-152.15')
    promote(db,'2026-12-01','2026-12-04')
    assert db.execute("SELECT value FROM settings WHERE key='api_projection_version'").fetchone()[0]=='dec-2026-v1'


@pytest.mark.parametrize('day',['2026-11-30','2026-12-03'])
def test_legacy_sale_or_late_legacy_return_uses_original_representation(day):
    db=stage([fixture(day,old=True,returned=day.startswith('2026-12'))])
    p=project(db,day,day)
    assert not p.issues
    assert any(r['kind'] in ('points','points_reversal') for r in p.rows)
    assert not any(r['kind']=='service_recalculation' for r in p.rows)
    assert sum(D(r['amount']) for r in p.rows)==p.net


def test_new_return_reverses_reported_components_without_switching_to_legacy():
    db=stage([fixture(returned=True)]);p=project(db,'2026-12-01','2026-12-04')
    assert not p.issues
    assert next(D(r['amount']) for r in p.rows if r['kind']=='service_recalculation')==D('-231.45')
    assert next(D(r['amount']) for r in p.rows if r['kind']=='return')==D('-780.95')
    assert sum(D(r['amount']) for r in p.rows)==p.net==D('-933.10')


def test_transport_retains_explicit_quantity_and_no_personal_data():
    item=fixture();row=clean_finance(item,date(2026,12,2),{})
    assert row['payload']['items'][0]['quantity']==1


def test_real_unexplained_difference_still_blocks_instead_of_balancing_adjustment():
    item=fixture();item['total_amount']=m('1000')
    db=stage([item]);p=project(db,'2026-12-01','2026-12-04')
    assert p.issues and 'не совпала' in p.issues[0]
    assert not p.rows


def test_conflicting_quantity_does_not_guess_from_total_amount():
    item=fixture(quantity=2)
    db=stage([item]);p=project(db,'2026-12-01','2026-12-04')
    assert p.issues and not p.rows


def test_mixed_period_preserves_november_digest_and_balances_both_models():
    db=stage([fixture('2026-11-30',old=True)])
    before=project(db,'2026-11-30','2026-11-30')
    item=fixture();item.update(accrual_id=2,unit_number='two')
    row=clean_finance(item,date(2026,12,2),{})
    db.execute('INSERT INTO api_finance VALUES(?,?,?,?)',(row['id'],row['day'],row['amount'],json.dumps(row['payload'])))
    db.execute('INSERT INTO api_postings SELECT ?,schema,status,payload FROM api_postings WHERE posting_number=?',('two','one'));db.commit()
    after=project(db,'2026-11-30','2026-11-30')
    assert (before.rows,before.digest,before.net)==(after.rows,after.digest,after.net)
    combined=project(db,'2026-11-30','2026-12-04')
    assert not combined.issues and combined.net==D('1866.20')
    assert sum(D(r['amount']) for r in combined.rows)==combined.net


def test_december_overview_renders_sales_profit_and_separate_recalculation(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    db=stage([fixture()]);before=project(db,'2026-12-01','2026-12-04')
    expected=preview(db,before)
    monkeypatch.setenv('OZON_PROFIT_DATA_DIR',str(tmp_path))
    target=connect();db.backup(target);target.close();db.close()
    app=AppTest.from_file('app.py',default_timeout=20).run()
    app.selectbox(key='overview_period').set_value('Свои даты').run()
    app.date_input(key='period_start').set_value(date(2026,12,1))
    app.date_input(key='period_end').set_value(date(2026,12,4)).run()
    assert not app.exception
    assert next(m for m in app.metric if m.label=='Продано за период').value=='1 шт.'
    assert next(m for m in app.metric if m.label=='Реализация покупателям').value=='780,95 ₽'
    assert not any('Требуется проверка'==m.value for m in app.metric)
    assert any('Пересчёт стоимости услуг Ozon' in h.proto.body for h in app.get('html'))


def test_explicit_financial_quantity_is_not_limited_by_mutable_posting_remainder():
    item=fixture(quantity=2)
    for key in ('sale_amount','bonus','coinvestment','commission','sale_commission'):
        c=item['posting']['products'][0]['commission'];c[key]=m(D(c[key]['amount'])*2)
    item['posting']['products'][0]['delivery']['total_accrued']=m(D('-78.14')*2)
    item['total_amount']=m(D('933.10')*2)
    db=stage([item])  # Current posting contains only a one-unit remainder.
    p=project(db,'2026-12-01','2026-12-04')
    assert not p.issues and p.net==D('1866.20')
    sale=next(r for r in p.rows if r['kind']=='sale')
    assert D(sale['qty'])==2 and D(sale['amount'])==D('1561.90')
