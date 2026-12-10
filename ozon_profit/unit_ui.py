"""Editable UNIT calculator with complete reference tables and persisted drafts."""
import copy
from datetime import date
from io import BytesIO
import pandas as pd
import streamlit as st
from . import unit_store as store
from .unit_economics import calculate,reference,UnitError
from .presentation import cash,units
from .kpi import metric

from .unit_inputs import GROUPS,PERCENTS,BOOLS,OPTIONS,defaults,examples,DEFAULTS


def compare_examples():
    rows=[]
    for data in examples():
        values=calculate(data)['values']
        for key in ('O','AL','BO','CU','CY','DP','EB','EE'):
            expected=float(data['expected'][key]);actual=float(values[key]);difference=actual-expected
            rows.append({'Пример':data['B'],'Показатель':reference()['headers'][key],
                'В файле, ₽':expected,'По полным справочникам, ₽':actual,
                'Разница, ₽':difference,'Проверка':'Совпадает' if abs(difference)<.005 else 'Расхождение'})
    return pd.DataFrame(rows)


def export(data,result):
    from openpyxl import Workbook
    book=Workbook();sheet=book.active;sheet.title='Расчёт'
    sheet.append(['Плановая юнит-экономика',result['version'],result['mode']])
    sheet.append(['Показатель','Значение'])
    for key,value in {**data,**result['values']}.items():
        if key in reference()['headers'] and value is not None:
            sheet.append([reference()['headers'][key],float(value) if not isinstance(value,(str,bool)) else value])
    sheet2=book.create_sheet('Маршруты');sheet2.append(['Схема','Откуда','Куда','Заказы','Возвраты','Доставка','Обратно'])
    for row in result['routes']:sheet2.append([row[k] for k in ('scheme','origin','destination','orders','returns')]+[float(row[k]) for k in ('forward','reverse')])
    assumptions=book.create_sheet('Параметры')
    assumptions.append(['Плановый расчёт по снимку тарифов из шаблона, не фактические начисления API'])
    for note in result.get('expanded_reference',[]):assumptions.append([note])
    for key in ('fbo_clusters','fbs_clusters','closed'):assumptions.append([key,', '.join(data.get(key,[]))])
    for name,value in data.get('weights',{}).items():assumptions.append([name,value])
    for s in book:
        for row in s:
            for cell in row:
                if isinstance(cell.value,str):cell.data_type='s'
    buf=BytesIO();book.save(buf);return buf.getvalue()


def legacy_page(db):
    st.header('Юнит-экономика')
    st.caption('Плановый калькулятор по шаблону Заряжай × TabLab 1.2 от 04.12. Тарифы — снимок из предоставленного файла; их актуальность проверяйте перед планированием. Редактируемые ставки не обновляются из API автоматически.')
    records=store.list_scenarios(db);by_id={row['id']:row for row in records}
    if '_unit_select_next' in st.session_state:
        st.session_state['unit_selected']=st.session_state.pop('_unit_select_next')
    status=st.empty()
    if '_unit_saved' in st.session_state:status.success(st.session_state.pop('_unit_saved'))
    scope=st.radio('Применять себестоимость',['С выбранной даты','Ко всей истории товара'],horizontal=True,key='unit_cost_scope')
    since=st.date_input('Себестоимость из юнит-экономики действует с',store.today(),key='unit_cost_since',format='DD.MM.YYYY',disabled=scope=='Ко всей истории товара')
    if scope=='Ко всей истории товара':since=date.min
    st.caption('При сохранении себестоимость автоматически обновляется в «Товарах» по артикулу. С выбранной даты заменяются и более поздние записи стоимости; история до неё сохраняется. «Ко всей истории» пересчитает стоимость во всех периодах. Пустая себестоимость не изменяет текущую стоимость товара.')
    from .unit_bulk_ui import excel_panel,table_page
    excel_panel(db,since)
    view=st.radio('Добавление и просмотр',['Один товар','Таблица товаров'],horizontal=True,key='unit_view')
    if view=='Таблица товаров':
        table_page(db,since)
        return
    with st.expander('Сверка с исходным шаблоном'):
        st.caption('Используются все строки справочников комиссий и логистики. В Excel часть формул ограничивала диапазоны. Сравнение ниже относится к трём сохранённым примерам файла; ваши товары рассчитываются заново по полным таблицам.')
        if st.button('Сверить примеры шаблона',key='unit_compare'):
            comparison=compare_examples()
            if (comparison['Проверка']=='Расхождение').any():st.warning('Есть расхождения с сохранёнными результатами файла — см. таблицу.')
            else:st.success('Все проверяемые суммы трёх примеров совпали с точностью до копейки.')
            st.dataframe(comparison,hide_index=True,width='stretch')
    new,example=st.columns(2)
    if new.button('Новый товар',key='unit_new'):
        st.session_state['unit_selected']=None;st.session_state['_unit_draft']=defaults();st.session_state['_unit_token']=st.session_state.get('_unit_token',0)+1
    if example.button('Открыть пример шаблона',key='unit_example'):
        st.session_state['unit_selected']=None;st.session_state['_unit_draft']=examples()[0];st.session_state['_unit_token']=st.session_state.get('_unit_token',0)+1
    with st.container():
        if records:
            rows=[]
            for record in records:
                try:
                    v=calculate(record['data'])['values'];rows.append({'Сценарий':record['id'],'Артикул':record['sku'],'Прибыль, ₽':float(v['EE']),'Маржа, %':float(v['EF']*100) if v['EF'] is not None else None,'ROI, %':float(v['EG']*100) if v['EG'] is not None else None,'Статус':'Рассчитан'})
                except UnitError as exc:rows.append({'Сценарий':record['id'],'Артикул':record['sku'],'Статус':'Черновик: '+str(exc)})
            st.dataframe(pd.DataFrame(rows),hide_index=True,width='stretch')
    selected=st.selectbox('Сохранённый товар / сценарий',[None]+list(by_id),format_func=lambda i:'Новый товар' if i is None else by_id[i]['sku']+' · №'+str(i),key='unit_selected')
    source=by_id[selected]['data'] if selected is not None else st.session_state.get('_unit_draft',defaults())
    prefix='unit_edit_'+str(selected)+'_'+str(st.session_state.get('_unit_token',0))+'_'
    data=copy.deepcopy(source);data.pop('expected',None)
    data['name']=st.text_input('Название товара (необязательно)',value=source.get('name',''),key=prefix+'name')
    mode=st.selectbox('Показывать расчёт',['Всего','На заказ','На продажу'],key='unit_mode')
    st.caption('Цены, доли и налоговые ставки — ваши плановые предположения. Пустое значение не означает ноль. Сохраните изменения перед переключением товара. Выручка здесь считается по предельной цене согласно шаблону; «Баллы Ozon» — расчётная разница цен, не фактические декабрьские начисления. ROI — прибыль / себестоимость выкупов; это отдельный показатель от ROMI в «Обзоре».')
    ref=reference()
    for title,keys in GROUPS:
        with st.expander(title,expanded=title=='Товар и цена'):
            cols=st.columns(2)
            for index,key in enumerate(keys):
                label=ref['headers'][key];value=source.get(key,DEFAULTS.get(key));widget_key=prefix+key
                if key in ('J','L'):label+=' · вручную, пусто = справочник'
                elif key in PERCENTS:label+=' · %'
                if key=='N':label+=' · используется, если цена покупателя не задана'
                with cols[index%2]:
                    if key in BOOLS:data[key]=st.checkbox(label,value=bool(value),key=widget_key)
                    elif key=='B':data[key]=st.text_input(label,value=value or '',max_chars=120,key=widget_key)
                    elif key in ('C','D','AB') or key in OPTIONS:
                        if key=='C':options=sorted({row[1] for row in ref['commissions']})
                        elif key=='D':options=sorted({row[2] for row in ref['commissions'] if row[1]==data.get('C')})
                        elif key=='AB':options=sorted({row[0] for row in ref['cross']})
                        else:options=OPTIONS[key]
                        if key in ('C','D') and value and value not in options:options=[value]+options
                        data[key]=st.selectbox(label,options,index=options.index(value) if value in options else None,accept_new_options=key in ('C','D'),key=widget_key)
                    else:
                        percent=key in PERCENTS
                        if widget_key not in st.session_state:
                            st.session_state[widget_key]=float(value)*100 if value is not None and percent else float(value) if value is not None else None
                        # A None widget default lets clearing a saved numeric input
                        # remain empty instead of resurrecting its previous value.
                        data[key]=st.number_input(label,min_value=0.,max_value=100. if percent else None,value=None,step=1. if key in ('Q','CO') else .1 if percent else .01,key=widget_key)
                        if data[key] is not None and percent:data[key]/=100
    with st.expander('Кластеры отгрузки и распределение заказов'):
        for key,label in [('fbo_clusters','Где размещаем FBO'),('fbs_clusters','Откуда отгружаем FBS'),('closed','Закрытые кластеры доставки')]:
            data[key]=st.multiselect(label,ref['clusters'],default=source.get(key,[]),key=prefix+key)
        st.caption('Начальные доли — пример из шаблона, не история вашего магазина. Задайте свои проценты. Для открытых кластеров калькулятор нормирует их сумму и распределяет целые штуки накопительным округлением, как шаблон.')
        frame=pd.DataFrame([{'Кластер':name,'Доля, %':float(source.get('weights',{}).get(name,0))*100 if source.get('weights',{}).get(name,0) is not None else None} for name in ref['clusters']])
        edited=st.data_editor(frame,hide_index=True,disabled=['Кластер'],column_config={'Доля, %':st.column_config.NumberColumn(min_value=0,max_value=100)},key=prefix+'weights')
        data['weights']={row['Кластер']:row['Доля, %']/100 if not pd.isna(row['Доля, %']) else None for row in edited.to_dict('records')}
    a,b,c=st.columns(3)
    if a.button('Сохранить товар',key='unit_save',type='primary'):
        try:
            identifier=store.save(db,data,selected,since)
            st.session_state['_unit_select_next']=identifier
            st.session_state['_unit_saved']='Сохранён сценарий №'+str(identifier)
            st.rerun()
        except ValueError as exc:st.error(str(exc))
    if b.button('Сохранить копию',key='unit_copy'):
        try:
            identifier=store.save(db,data,since=since)
            st.session_state['_unit_select_next']=identifier
            st.session_state['_unit_saved']='Сохранена копия №'+str(identifier)
            st.rerun()
        except ValueError as exc:st.error(str(exc))
    if selected is not None:
        confirm=st.checkbox('Подтверждаю удаление этого сценария',key=prefix+'delete_confirm')
        if c.button('Удалить сценарий',disabled=not confirm,key='unit_delete'):
            store.remove(db,selected);st.session_state['_unit_select_next']=None
            st.session_state['_unit_draft']=defaults()
            st.session_state['_unit_token']=st.session_state.get('_unit_token',0)+1
            st.rerun()
    # Recalculate from current inputs every rerun: never retain a stale result.
    try:result=calculate(data,mode)
    except UnitError as exc:
        st.info(str(exc));return
    v=result['values'];cards=st.columns(4)
    metric(cards[0],'unit_profit','Плановая прибыль',cash(v['EE']))
    metric(cards[1],'unit_margin','Плановая маржа',f"{v['EF']*100:.2f} %".replace('.',',') if v['EF'] is not None else 'Нет данных')
    metric(cards[2],'unit_roi','ROI · прибыль / себестоимость',f"{v['EG']*100:.2f} %".replace('.',',') if v['EG'] is not None else 'Нет данных')
    metric(cards[3],'unit_sales','Плановые выкупы',units(v['AP']+v['BI']))
    for note in result['expanded_reference']:
        st.info(note+' Использован полный справочник; результат может отличаться от ограниченных формул Excel.')
    show=['O','Z','Y','AL','BO','BR','BY','CD','CE','CI','CP','CU','CY','DC','DG','DM','DP','DS','DZ','EA','EB','EE']
    st.dataframe(pd.DataFrame([{'Статья':('Расчётная скидка по шаблону' if key=='Y' else ref['headers'][key]),'Сумма, ₽':float(v[key])} for key in show]),hide_index=True,width='stretch')
    with st.expander('Подробный расчёт и маршруты'):
        st.dataframe(pd.DataFrame(result['routes']),hide_index=True,width='stretch')
        st.dataframe(pd.DataFrame([{'Ячейка шаблона':key,'Показатель':ref['headers'].get(key,key),'Значение':float(value) if value is not None else None} for key,value in v.items()]),hide_index=True,width='stretch')
    st.download_button('Скачать расчёт Excel',export(data,result),file_name='unit-economics.xlsx',mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',key='unit_export')


def page(db):
    if st.toggle('Подробный калькулятор',value=False,key='unit_detailed'):
        legacy_page(db)
    else:
        from .unit_compact_ui import page as compact_page
        compact_page(db)
