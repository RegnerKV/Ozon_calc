from ui_harness import archived_unit_app
from io import BytesIO
from copy import deepcopy
from decimal import Decimal as D
import json
from openpyxl import Workbook,load_workbook
import pytest
from streamlit.testing.v1 import AppTest
from ozon_profit.core import connect,save_cost,set_setting,import_operations,calculate
from ozon_profit.seller_api import init_tables
from ozon_profit import unit_simple as plan,unit_simple_io as files,unit_store as store,unit_multi as multi
from ozon_profit.unit_actual import report
from ozon_profit.unit_compare_ui import legacy_comparison as comparison
from test_december_finance import stage,fixture


def bytes_book(b):
    out=BytesIO();b.save(out);return out.getvalue()


def put_row(sheet,line,data):
    for i,name in enumerate(files.HEADERS,1):
        cell=sheet.cell(line,i);cell.value=data.get(name)
        if isinstance(cell.value,str):cell.data_type='s'


def test_source_template_roundtrips_literal_article_and_core_parameters():
    b=load_workbook(BytesIO(files.template()));sheet=b['Шаблон']
    assert [c.value for c in sheet[1]]==multi.headers() and sheet.max_column==36
    put_row(sheet,2,{'Артикул':'=ARTICLE','Предельная цена, ₽':1000,'Соинвест, %':50,'Себестоимость, ₽':123.45})
    scan=files.scan(bytes_book(b));assert not scan['orphans']
    data=scan['items'][0][1];assert data['B']=='=ARTICLE'
    assert plan.buyer_price(data)==500 and data['P']==123.45
    assert files.scan(files.template([{'data':data}]))['items'][0][1]==data


def test_orphan_cost_is_preserved_and_valid_rows_can_be_reviewed():
    b=load_workbook(BytesIO(files.template()));s=b['Шаблон']
    put_row(s,2,{'Артикул':'known','Предельная цена, ₽':1000,'Соинвест, %':50,'Себестоимость, ₽':229})
    put_row(s,3,{'Себестоимость, ₽':62})
    result=files.scan(bytes_book(b));assert len(result['items'])==1
    assert result['orphans'][0]['Себестоимость, ₽']==62
    restored=load_workbook(BytesIO(files.orphan_file(result['orphans'])))
    assert restored['Шаблон']['E2'].value==62 and restored['Шаблон']['A2'].value is None
    db=connect(':memory:');store.save_many(db,result['items'],'2026-12-10')
    assert db.execute('SELECT count(*) FROM costs').fetchone()[0]==1
    assert db.execute('SELECT amount FROM costs').fetchone()[0]=='229.0'


def test_external_template_accepts_core_values_and_preserves_other_inputs():
    b=Workbook();s=b.active;s.title='Шаблон'
    s.append(['Артикул','Схема','Предельная цена, ₽','Соинвест, %','Себестоимость, ₽','Выкуп, %','ДРР на заказ, %','Остаток, шт.'])
    s.append(['sku','FBO',1500,50,200,80,10,99]);s.append(['▼ Примеры можно удалить'])
    data=files.scan(bytes_book(b))['items'][0][1]
    assert plan.buyer_price(data)==750
    assert data['_unit_buyout']==.8 and data['_unit_ad_order_pct']==.1
    assert data['_source_inputs']['Остаток, шт.']==99


@pytest.mark.parametrize('which,value',[('Предельная цена, ₽',-1),('Соинвест, %',100),('Соинвест, %',-1),('Себестоимость, ₽',-1)])
def test_bad_manual_inputs_block_import(which,value):
    b=load_workbook(BytesIO(files.template()));row={'Артикул':'sku','Предельная цена, ₽':1000,'Соинвест, %':50,'Себестоимость, ₽':100};row[which]=value
    put_row(b['Шаблон'],2,row)
    with pytest.raises(ValueError):files.scan(bytes_book(b))


def test_api_components_reconcile_and_report_does_not_mutate_actual_database():
    db=stage([fixture()]);before=[tuple(r) for r in db.execute('SELECT * FROM operations')]
    actual=report(db,'2026-12-01','2026-12-04','demo')
    assert actual['units']==1 and actual['sold']==1 and actual['returned']==0
    assert actual['values']['revenue']==D('780.95')
    assert actual['values']['recalculation']==D('231.45')
    assert actual['values']['commission']==D('-8.97')
    assert actual['values']['logistics']==D('-78.14')
    assert actual['values']['forward'] is None  # aggregate does not establish a forward split
    assert actual['values']['costs']==-100
    assert actual['values']['profit']==D('801.862')
    assert sum(r['amount'] for r in actual['rows'])==D('933.10')
    assert [tuple(r) for r in db.execute('SELECT * FROM operations')]==before


def add_fee(db,shared=False):
    fee={'type_name':'Acquiring','accrued':{'amount':'-3','currency':'RUB'}}
    payload={'operation_type':'NON_ITEM','non_item_fee':fee} if shared else {'operation_type':'ITEM','items':[{'sku':987,'fees':[fee]}]}
    db.execute('INSERT INTO api_finance VALUES(?,?,?,?)',('accrual:22','2026-12-03','-3',json.dumps(payload)));db.commit()


def test_service_subtypes_keep_exact_amount_without_allocating_shared_fees():
    db=stage([fixture()]);add_fee(db)
    actual=report(db,'2026-12-01','2026-12-04','demo')
    assert actual['values']['acquiring']==-3
    assert actual['values']['profit']==D('798.862')
    db2=stage([fixture()]);add_fee(db2,shared=True)
    actual=report(db2,'2026-12-01','2026-12-04','demo')
    assert actual['shared'][0]['amount']==-3
    assert actual['values']['acquiring'] is None  # total article fee unknown while common fees remain unassigned
    assert actual['values']['profit'] is None
    assert sum(r['amount'] for r in actual['rows'])==D('933.10')


def test_reconciled_delivery_splits_only_when_sum_matches_total():
    db=stage([fixture()]);raw=json.loads(db.execute('SELECT payload FROM api_finance').fetchone()[0])
    delivery=raw['items'][0]['delivery']
    delivery['services']=[{'type_name':'forward_logistics','accrued':{'amount':'-50'}},{'type_name':'reverse_logistics','accrued':{'amount':'-28.14'}}]
    db.execute('UPDATE api_finance SET payload=?',(json.dumps(raw),));db.commit()
    v=report(db,'2026-12-01','2026-12-04','demo')['values']
    assert v['forward']==-50 and v['reverse']==D('-28.14') and v['logistics']==0
    delivery['services'][0]['accrued']['amount']='-40'
    db.execute('UPDATE api_finance SET payload=?',(json.dumps(raw),));db.commit()
    v=report(db,'2026-12-01','2026-12-04','demo')['values']
    assert v['logistics']==D('-78.14') and v['forward'] is None


def test_new_returns_and_zero_volume_never_divide_by_zero_or_guess_unit_values():
    db=stage([fixture(returned=True)])
    actual=report(db,'2026-12-01','2026-12-04','demo')
    assert actual['units']==-1 and actual['values']['revenue']==D('-780.95')
    rows,_=comparison({'B':'demo','N':1000,'I':.5,'P':100},actual)
    assert all(r['Факт'] is None for r in rows)
    rows,_=comparison({'B':'demo','N':1000,'I':.5,'P':100},actual,True)
    assert next(r['Факт'] for r in rows if r['key']=='revenue')==D('-780.95')
    assert all(r['План'] is None for r in rows)


def test_restocks_recover_historical_costs_and_counts_only_returns_once():
    db=connect(':memory:');init_tables(db);save_cost(db,'sku','Name','2026-01-01','10')
    import_operations(db,b'unit-return','synthetic.xlsx',[
        dict(id='sale',day='2026-12-01',kind='sale',sku='sku',order_no='order',qty=3,amount=300),
        dict(id='return',day='2026-12-02',kind='return',sku='sku',order_no='order',qty=1,amount=-100),
        dict(id='restock',day='2026-12-02',kind='restock',sku='sku',order_no='order',qty=1,amount=0),
    ])
    actual=report(db,'2026-12-01','2026-12-04','sku')
    assert actual['units']==2 and actual['values']['costs']==-20
    assert actual['values']['profit']==calculate(db,'2026-12-01','2026-12-04')['profit']


def test_saved_plan_is_frozen_and_future_actual_changes_do_not_rebase_it():
    db=stage([fixture()]);data=plan.capture(db,{'B':'demo','N':1000,'I':.5,'P':100},'2026-12-01','2026-12-04')
    identifier=store.save(db,data,since='2026-12-10')
    original=deepcopy(data['_unit_basis']);expected=plan.evaluate(data)
    add_fee(db)
    actual=report(db,'2026-12-01','2026-12-04','demo')
    comparison(data,actual)
    saved=store.list_scenarios(db)[0]['data']
    assert saved['_unit_basis']==original
    assert plan.evaluate(saved)==expected
    assert actual['values']['acquiring']==-3
    assert expected['values']['profit'] is not None


def test_missing_history_no_fabricated_profit_but_manual_assumptions_are_possible():
    db=connect(':memory:');init_tables(db)
    d=plan.capture(db,{'B':'new','N':200,'I':.1,'P':100},'2026-11-01','2026-11-30')
    v=plan.evaluate(d);assert v['values']['revenue']==180 and v['values']['profit'] is None
    d['_unit_overrides']={'commission':10,'logistics':20,'services':0,'advertising':5}
    assert plan.evaluate(d)['values']['profit']==D('37.8')


def test_source_ui_calculates_buyer_and_upserts_not_duplicates(tmp_path,monkeypatch):
    monkeypatch.setenv('OZON_PROFIT_DATA_DIR',str(tmp_path))
    app=archived_unit_app().run()
    app.sidebar.radio[0].set_value('Юнит-экономика').run()
    assert not app.toggle
    assert len(app.text_input)==1
    assert len([w for w in app.number_input if w.key.startswith('simple_None_0_') and w.key!='simple_None_0_storage'])==30
    assert {w.label for w in app.selectbox if w.label in multi.choices()}==set(multi.choices())
    app.text_input(key='simple_None_0_B').set_value('NEW')
    app.number_input(key='simple_None_0_N').set_value(1000)
    app.number_input(key='simple_None_0_I').set_value(50)
    app.number_input(key='simple_None_0_P').set_value(123).run()
    app.button(key='simple_save').click().run()
    assert not app.exception
    assert any(m.label=='Плановая цена покупателя' and m.value=='500,00 ₽' for m in app.metric)
    app.button(key='simple_save').click().run()
    db=connect(tmp_path/'profit.db');assert len(store.list_scenarios(db))==1
    assert db.execute("SELECT amount FROM costs WHERE sku='NEW'").fetchone()[0]=='123.0';db.close()
    app.sidebar.radio[0].set_value('План / факт').run()
    assert not app.exception
    assert app.selectbox(key='compare_sku').value=='NEW'
    frame=next(f.value for f in app.dataframe if 'План, ₽' in f.value.columns)
    assert frame.loc[frame['Статья']=='Цена покупателя','План, ₽'].iloc[0]=='500,00 ₽'
    assert set(frame['Факт, ₽'])=={'Нет данных'}


def test_cost_fallback_uses_current_catalog_cost_not_old_history_date():
    db=connect(':memory:');init_tables(db)
    save_cost(db,'sku','Name','2026-01-01','10');save_cost(db,'sku','Name','2026-12-01','20')
    data=plan.capture(db,{'B':'sku','N':200,'I':.1,'P':None},'2026-11-01','2026-11-30')
    assert plan.evaluate(data)['values']['costs']==-20


def test_invalid_coinvest_is_rejected_even_without_a_price():
    with pytest.raises(ValueError):plan.buyer_price({'N':None,'I':1})


def test_complete_history_retains_known_zero_but_missing_data_stays_missing():
    db=stage([fixture()]);data=plan.capture(db,{'B':'demo','N':1000,'I':.5,'P':100},'2026-12-01','2026-12-04')
    assert data['_unit_basis']['values']['advertising']=='0'
    assert plan.evaluate(data)['values']['advertising']==0
    assert 'forward' not in data['_unit_basis']['values']


def test_legacy_price_is_adapted_but_clearing_new_manual_price_stays_empty():
    old={'B':'sku','M':2300,'N':None,'I':.6,'P':100}
    assert plan.parameters(old)['N']==5750
    assert plan.buyer_price(old)==2300
    new={**old,'_unit_model':plan.MODEL}
    assert plan.buyer_price(new) is None
    exported=files.scan(files.template([{'data':old}]))
    assert exported['items'][0][1]['N']==5750


def test_advertising_labels_remain_advertising_when_api_service_details_are_present():
    db=stage([fixture()])
    payload={'operation_type':'ITEM','items':[{'sku':987,'fees':[{'type_name':'PayPerClick','accrued':{'amount':'-3','currency':'RUB'}}]}]}
    db.execute('INSERT INTO api_finance VALUES(?,?,?,?)',('accrual:22','2026-12-03','-3',json.dumps(payload)));db.commit()
    actual=report(db,'2026-12-01','2026-12-04','demo')
    assert actual['values']['advertising']==-3
    assert actual['values']['profit']==D('798.862')
