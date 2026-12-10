"""Plan and actual article unit economics on the same monetary/quantity basis."""
from io import BytesIO
from collections import defaultdict
import pandas as pd
import streamlit as st
from openpyxl import Workbook
from . import unit_store as store,unit_simple as plan
from .unit_actual import report,LABELS
from .presentation import cash,units
from .ui_pages import today,latest_period
from .unit_io import _finish


def legacy_comparison(planned,actual,period=False):
    p=plan.evaluate(planned);net=actual['units']
    plan_scale=net if period and net is not None and net>0 else None if period else 1
    fact_scale=1 if period else net if net is not None and net>0 else None
    rows=[]
    for key,label in LABELS.items():
        pv=p['values'].get(key);fv=actual['values'].get(key)
        if key=='profit' and (planned.get('_unit_overrides') or {}).get('extra'):fv=None
        rows.append({'key':key,'Статья':label,
            'План':pv*plan_scale if pv is not None and plan_scale is not None else None,
            'Факт':fv/fact_scale if fv is not None and fact_scale is not None else None})
    return rows,p


def page(db):
    from . import unit_pnl,unit_plan
    st.header('План / факт юнит-экономики')
    records=store.list_scenarios(db);names={r['sku']:r['name'] for r in db.execute('SELECT sku,name FROM products')}
    for r in records:names.setdefault(r['sku'],r['data'].get('name') or r['sku'])
    if not names:st.info('Добавьте артикул или загрузите данные магазина.');return
    sku=st.selectbox('Артикул',sorted(names),format_func=lambda v:v+' · '+names[v],key='compare_sku')
    a,b=latest_period(db);left,right=st.columns(2)
    start=left.date_input('Период с',a,key='compare_start',format='DD.MM.YYYY');end=right.date_input('Период по',b,key='compare_end',format='DD.MM.YYYY')
    if end<start:st.error('Проверьте даты.');return
    candidates={r['id']:r for r in records if r['sku']==sku};ordered=[r[0] for r in db.execute('SELECT id FROM unit_scenarios WHERE sku=? ORDER BY updated DESC,id DESC',(sku,))]
    selected=st.selectbox('Вариант плана',ordered,format_func=lambda i:'Вариант '+str(i),key='compare_plan') if len(ordered)>1 else ordered[0] if ordered else None
    data=candidates[selected]['data'] if selected is not None else {'B':sku}
    mode=st.radio('Сравнивать',['На одну проданную штуку','За период при фактическом объёме'],horizontal=True,key='compare_mode')
    actual=report(db,start,end,sku);rows,p=unit_pnl.comparison(data,actual,mode.startswith('За период'))
    counts=st.columns(3)
    for col,key,label in zip(counts,('sold','returned','units'),('Продано','Возвращено','После возвратов')):col.metric(label,units(actual[key]) if actual[key] is not None else 'Нет данных')
    st.caption('План и факт — после зачёта соинвеста. На штуку: суммы периода / (проданные − возвращённые изделия). Общая логистика — подытог, повторно не вычитается. Минус — списания, плюс — поступления и возмещения. Операции относятся к финансовым датам; это не когорта оформленных заказов.')
    st.caption('Плановый Кр рассчитан для артикула отдельно. Фактические пересчёты и выплаты без расшифровки по услугам входят в «Прочее»; выдуманного распределения нет. Факт объединяет схемы продаж выбранного артикула.')
    if actual['units'] is None or actual['units']<=0:st.info('Нет положительного количества после возвратов: суммы на штуку и масштабирование плана за период не определены.')
    if actual['reason']:st.warning(actual['reason'])
    def display(value):return cash(value) if value is not None else 'Нет данных'
    frame=pd.DataFrame([{'Статья':r['Статья'],'План, ₽':display(r['План']),'Факт, ₽':display(r['Факт'])} for r in rows])
    st.dataframe(frame,hide_index=True,width='stretch',height=850,key='unit_comparison')
    if data.get('_plan_saved_at'):st.caption('План сохранён '+data['_plan_saved_at']+'. Тарифная дата: '+data['_plan_settings']['as_of']+'. Период факта план не изменяет.')
    for reason in p['reasons']:st.caption('План: '+reason)
    st.caption('Факт: начисления Seller API / загруженные отчёты. Себестоимость — исторический справочник; налог — резерв приложения. НДС и взносы ИП не являются списаниями Ozon и без подтверждения показаны как «Нет данных». Итог факта скрыт, если в плане есть неподтверждённые внешние расходы или НДС.')
    if actual['shared']:
        with st.expander('Общие списания магазина — без артикула'):
            grouped=defaultdict(float)
            for row in actual['shared']:grouped[row['label']]+=float(row['amount'])
            st.dataframe(pd.DataFrame([{'Статья':k,'За весь магазин, ₽':v} for k,v in grouped.items()]),hide_index=True,width='stretch')
            st.caption('Не добавлены в «Прочее» выбранного артикула: привязка товара неизвестна.')
    with st.expander('Расшифровка «Прочее»'):
        known={'revenue','commission','acquiring','logistics',*unit_plan.LOG_KEYS,'advertising','crossdock','storage'}
        other=[{'Дата':r['day'],'Статья':r['label'],'Сумма, ₽':float(r['amount'])} for r in actual['rows'] if r['category'] not in known]
        if other:st.dataframe(pd.DataFrame(other),hide_index=True,width='stretch')
        else:st.caption('Прочих привязанных начислений за период нет.')
    book=Workbook();sheet=book.active;sheet.title='План и факт';sheet.append(['Артикул',sku,str(start),str(end),mode]);sheet.append(['Статья','План, ₽','Факт, ₽'])
    for r in rows:sheet.append([r['Статья'],float(r['План']) if r['План'] is not None else None,float(r['Факт']) if r['Факт'] is not None else None])
    st.download_button('Скачать сравнение Excel',_finish(book),file_name='unit-plan-fact.xlsx',key='compare_export')

# The public comparison uses the same engine as the screen.
from .unit_pnl import comparison
