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


def comparison(planned,actual,period=False):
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
    st.header('План / факт юнит-экономики')
    records=store.list_scenarios(db)
    names={r['sku']:r['name'] for r in db.execute('SELECT sku,name FROM products')}
    for r in records:names.setdefault(r['sku'],r['data'].get('name') or r['sku'])
    names.update({r[0]:names.get(r[0],r[0]) for r in db.execute("SELECT DISTINCT sku FROM operations WHERE sku<>''")})
    if not names:st.info('Добавьте артикул в юнит-экономику или загрузите данные магазина.');return
    sku=st.selectbox('Артикул',sorted(names),format_func=lambda v:v+' · '+names[v],key='compare_sku')
    a,b=latest_period(db);left,right=st.columns(2)
    start=left.date_input('Период с',a,key='compare_start',format='DD.MM.YYYY')
    end=right.date_input('Период по',b,key='compare_end',format='DD.MM.YYYY')
    if end<start:st.error('Проверьте даты.');return
    candidates={r['id']:r for r in records if r['sku']==sku}
    selected=None
    if candidates:
        ordered=[r[0] for r in db.execute('SELECT id FROM unit_scenarios WHERE sku=? ORDER BY updated DESC,id DESC',(sku,))]
        if len(ordered)>1:selected=st.selectbox('Вариант плана',ordered,format_func=lambda i:'Вариант '+str(ordered.index(i)+1)+' · '+str((candidates[i]['data'].get('_unit_basis') or {}).get('saved_at','ранее сохранённый')),key='compare_plan')
        else:selected=ordered[0]
    data=candidates[selected]['data'] if selected is not None else {'B':sku}
    if not data.get('_unit_basis'):st.info('Для фиксации плановых удержаний откройте этот артикул в простом режиме «Юнит-экономики» и сохраните план. Уже известные цена и себестоимость показаны ниже.')
    mode=st.radio('Сравнивать',['На одну проданную штуку','За период при фактическом объёме'],horizontal=True,key='compare_mode')
    actual=report(db,start,end,sku);rows,p=comparison(data,actual,mode.startswith('За период'))
    counts=st.columns(3)
    counts[0].metric('Продано',units(actual['sold']) if actual['sold'] is not None else 'Нет данных')
    counts[1].metric('Возвращено',units(actual['returned']) if actual['returned'] is not None else 'Нет данных')
    counts[2].metric('После возвратов',units(actual['units']) if actual['units'] is not None else 'Нет данных')
    st.caption('Суммы со знаком: поступления положительные, списания отрицательные. На штуку — суммы за период / (проданные − возвращённые изделия). Продажи и возвраты относятся к финансовым датам и могут быть из разных заказов.')
    if actual['units'] is None or actual['units']<=0:st.info('Нет положительного количества продаж после возвратов: фактические суммы на штуку и масштабирование плана за период не определены. Факт за период можно просмотреть отдельно.')
    if actual['reason']:st.warning(actual['reason'])
    if actual['issues']:st.dataframe(pd.DataFrame({'Что проверить':actual['issues']}),hide_index=True)
    def display(value):return cash(value) if value is not None else 'Нет данных'
    frame=pd.DataFrame([{'Статья':r['Статья'],'План, ₽':display(r['План']),'Факт, ₽':display(r['Факт'])} for r in rows])
    st.dataframe(frame,hide_index=True,width='stretch',key='unit_comparison')
    basis=p['basis']
    if basis.get('start'):st.caption('План: условия за '+basis['start']+' — '+basis['end']+', сохранены '+basis['saved_at']+'. '+p['note'])
    for reason in p['reasons']:st.caption('План: '+reason)
    if (data.get('_unit_overrides') or {}).get('extra'):st.caption('В плане есть внешние расходы, для которых в Ozon нет факта. Сопоставимый итог факта не определён.')
    st.caption('Факт: финансовые операции Seller API / загруженные отчёты. Себестоимость — из вашего справочника, налог — расчётный резерв по настройкам, а не уплата налога Ozon. Внешние расходы не определяются по API.')
    if actual['shared']:
        with st.expander('Общие расходы магазина — без распределения на артикул',expanded=True):
            grouped=defaultdict(float)
            for row in actual['shared']:grouped[row['label']]+=float(row['amount'])
            st.dataframe(pd.DataFrame([{'Статья':k,'За весь магазин, ₽':v} for k,v in grouped.items()]),hide_index=True,width='stretch')
            st.caption('Эти суммы не добавлены к фактическим списаниям выбранного артикула. Полный результат скрыт до подтверждения привязки.')
    with st.expander('Подтверждённые операции артикула'):
        st.dataframe(pd.DataFrame([{'Дата':r['day'],'Статья':r['label'],'Отправление':r['order'],'Сумма за период, ₽':float(r['amount'])} for r in actual['rows']]),hide_index=True,width='stretch')
    book=Workbook();sheet=book.active;sheet.title='План и факт';sheet.append(['Артикул',sku,str(start),str(end),mode]);sheet.append(['Статья','План, ₽','Факт, ₽'])
    for r in rows:sheet.append([r['Статья'],float(r['План']) if r['План'] is not None else None,float(r['Факт']) if r['Факт'] is not None else None])
    st.download_button('Скачать сравнение Excel',_finish(book),file_name='unit-plan-fact.xlsx',key='compare_export')
