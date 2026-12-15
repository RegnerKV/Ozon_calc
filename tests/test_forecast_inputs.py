"""Realistic incomplete plans: explicit FBS fallback, new SKUs and safe sources."""
from copy import deepcopy
from datetime import date
from decimal import Decimal as D
import json
from io import BytesIO
import pytest
from streamlit.testing.v1 import AppTest
from ozon_profit import forecast_inputs as inputs,unit_multi,unit_store
from ozon_profit.core import connect,set_setting,get_setting
from ozon_profit.open_order_forecast import report
from test_open_order_forecast import setup,posting,START,END,fingerprint,CITY
from test_api import client,Response
from test_december_finance import fixture


def as_fbs(db,point=None):
    p=posting();p['schema']='fbs'
    db.execute('UPDATE api_postings SET payload=?,schema=?',(json.dumps(p),'fbs'))
    db.execute('UPDATE api_order_snapshots SET payload=?,schemes=?',(json.dumps([p]),'fbs'))
    set_setting(db,'api_schemes','["fbs"]')
    data=unit_store.list_scenarios(db)[0]['data'];data=unit_multi.from_row({**unit_multi.to_row(data),'Схема':'FBS'},data)
    data['_plan_settings']['fbs_point']=point
    db.execute('UPDATE unit_scenarios SET payload=?',(json.dumps(data),));db.commit()
    inputs.save(db,settings(None),[])  # Reproduce the original missing-condition case.
    return p


def settings(point='pvz'):return dict(fbs_point=point,acquiring_pct=1.,lastmile_pct=.7)


def test_shared_fbs_point_unblocks_only_missing_condition_and_keeps_finances_and_plans():
    db=setup();as_fbs(db)
    missing=report(db,START,END)
    assert missing['total'] is None
    assert missing['rows'][0]['Откуда']==CITY and missing['rows'][0]['Куда']=='Красноярск'
    assert 'общую точку сдачи FBS' in missing['rows'][0]['Что проверить']
    assert 'Укажите Приёмка' not in missing['rows'][0]['Что проверить']
    inputs.save(db,settings(),[]);before=fingerprint(db)
    result=report(db,START,END)
    assert result['covered_units']==1 and result['total'] is not None
    assert fingerprint(db)==before
    assert unit_store.list_scenarios(db)[0]['data']['_plan_settings']['fbs_point'] is None


def test_fbs_fallback_never_replaces_existing_individual_point_or_assumes_free_intake():
    db=setup();as_fbs(db,point='sc')
    original=report(db,START,END)
    inputs.save(db,settings(),[])
    assert report(db,START,END)['total']==original['total']
    as_fbs(db,point=None);inputs.save(db,settings(None),[])
    assert report(db,START,END)['total'] is None


def test_new_product_uses_ozon_dimensions_without_requiring_full_unit_plan():
    db=setup(actual=[fixture()]);p=as_fbs(db);db.execute('DELETE FROM unit_scenarios');db.commit()
    api,session,_=client([Response({'result':[{'offer_id':'demo','sku':'987','depth':100,'height':100,'width':90,'dimension_unit':'mm','weight':200,'weight_unit':'g','attributes':[{'PRIVATE':'not retained'}]}]})])
    assert inputs.refresh_dimensions(db,api)==1
    assert session.calls[0][1]['json']['filter']['sku']==['987']
    assert inputs.stored_dimensions(db)['demo']=={'volume_l':'0.900000','weight_kg':'0.200'}
    inputs.save(db,settings(),[]);before=fingerprint(db);result=report(db,START,END)
    assert result['covered_units']==1 and result['total'] is not None
    assert not unit_store.list_scenarios(db) and fingerprint(db)==before
    assert 'габаритов Ozon' in result['rows'][0]['Что проверить']


def test_declared_units_are_converted_and_volumetric_weight_is_not_volume():
    assert inputs.dimensions(dict(depth=10,height=10,width=9,dimension_unit='cm',weight=200,weight_unit='g'))=={'volume_l':'0.900','weight_kg':'0.200'}
    assert inputs.dimensions(dict(volume_weight=1))=={'volume_l':None,'weight_kg':None}
    assert inputs.dimensions(dict(depth=0,height=10,width=9,dimension_unit='cm',weight=0,weight_unit='g'))=={'volume_l':None,'weight_kg':None}
    assert inputs.dimensions(dict(depth=1,height=1,width=1,dimension_unit='unknown'))['volume_l'] is None


def test_minimal_manual_inputs_and_previous_articles_survive_setting_changes():
    db=setup(actual=[fixture()]);as_fbs(db);db.execute('DELETE FROM unit_scenarios');db.commit()
    inputs.save(db,settings(),[{'Артикул':'demo','Объём, л':.9,'Вес, кг':.2}])
    assert report(db,START,END)['total'] is not None
    inputs.save(db,settings('courier'),[])
    assert inputs.load(db)['products']['demo']['volume_l']==.9
    for label in ('Объём, л','Вес, кг','Предельная цена, ₽'):
        with pytest.raises(ValueError):inputs.save(db,settings(),[{'Артикул':'new',label:0}])


def test_buyout_false_text_does_not_block_regular_order_and_true_stays_distinct():
    for flag,known in [('false',True),(False,True),(True,True)]:
        p=posting();p['products'][0]['is_marketplace_buyout']=flag
        result=report(setup([p]),START,END)
        assert (result['total'] is not None)==known
        assert result['rows'][0]['Откуда']==CITY


def test_missing_fields_have_clear_ui_placeholders_and_shared_point_can_be_saved(tmp_path,monkeypatch):
    db=setup();as_fbs(db)
    target=connect(tmp_path/'profit.db');db.backup(target);db.close();target.close()
    monkeypatch.setenv('OZON_PROFIT_DATA_DIR',str(tmp_path))
    app=AppTest.from_file('app.py',default_timeout=30).run()
    app.selectbox(key='overview_period').set_value('Свои даты').run()
    app.date_input(key='period_start').set_value(date.fromisoformat(START));app.date_input(key='period_end').set_value(date.fromisoformat(END)).run()
    assert not app.exception
    frame=next(d.value for d in app.dataframe if 'Отправление' in d.value.columns)
    assert frame.iloc[0]['Прибыль при выкупе, ₽ (оценка)']=='Нет данных'
    assert frame.iloc[0]['Откуда']==CITY
    app.selectbox(key='forecast_fbs_point').set_value('pvz')
    next(b for b in app.button if b.label=='Сохранить параметры прогноза').click().run()
    assert not app.exception
    assert next(m.value for m in app.metric if m.label=='Прогноз прибыли при 100% выкупе')!='Недостаточно данных'
    stored=connect(tmp_path/'profit.db');assert inputs.load(stored)['fbs_point']=='pvz';stored.close()


def test_failed_dimension_download_preserves_existing_cache_and_financials():
    from ozon_profit.seller_api import ApiError
    db=setup();db.execute('DELETE FROM unit_scenarios');db.commit()
    api,_,_=client([Response({'result':[dict(offer_id='demo',sku='987',depth=10,height=10,width=9,dimension_unit='cm',weight=200,weight_unit='g')]})])
    inputs.refresh_dimensions(db,api);before=fingerprint(db);cached=inputs.stored_dimensions(db)
    api,_,_=client([Response(status=403)])
    with pytest.raises(ApiError):inputs.refresh_dimensions(db,api)
    assert inputs.stored_dimensions(db)==cached and fingerprint(db)==before


def test_attributes_must_match_requested_article_and_unknown_buyout_flag_is_not_ordinary():
    db=setup();db.execute('DELETE FROM unit_scenarios');db.commit()
    from ozon_profit.seller_api import ApiError
    api,_,_=client([Response({'result':[dict(offer_id='other',sku='987',depth=10,height=10,width=9,dimension_unit='cm')]})])
    with pytest.raises(ApiError):inputs.refresh_dimensions(db,api)
    p=posting();p['products'][0]['is_marketplace_buyout']='unknown'
    assert report(setup([p]),START,END)['total'] is None


def test_owner_confirmed_pvz_is_applied_automatically_to_missing_fbs_setting():
    db=setup();as_fbs(db)
    db.execute("DELETE FROM settings WHERE key='open_forecast_inputs'");db.commit()
    result=report(db,START,END)
    assert inputs.load(db)['fbs_point']=='pvz'
    assert result['covered_units']==1 and result['total'] is not None
    assert unit_store.list_scenarios(db)[0]['data']['_plan_settings']['fbs_point'] is None
