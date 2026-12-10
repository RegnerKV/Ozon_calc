"""Source multi-item fields, with the same choices in Excel and dashboard."""
from datetime import date,timedelta
import copy
import pandas as pd
import streamlit as st
from . import unit_store as store,unit_simple as model,unit_simple_io as files,unit_multi as multi
from .unit_actual import context
from .presentation import cash


@st.cache_data(show_spinner=False)
def multi_template_bytes():return files.template()


@st.cache_data(show_spinner=False,max_entries=8)
def multi_export_bytes(records):return files.template(records)


def period():
    end=store.today().replace(day=1)-timedelta(days=1)
    with st.expander('Условия плана из Ozon'):
        a,b=st.columns(2)
        start=a.date_input('История с',end.replace(day=1),key='simple_history_start',format='DD.MM.YYYY')
        finish=b.date_input('История по',end,key='simple_history_end',format='DD.MM.YYYY')
        st.caption('Удержания оцениваются по истории артикула. Сохранение фиксирует период и суммы; просмотр факта их не меняет.')
    return start,finish


def cost_since():
    with st.expander('Когда обновлять себестоимость'):
        whole=st.checkbox('Применить ко всей истории товара',key='simple_cost_all')
        since=st.date_input('Новая себестоимость действует с',store.today(),key='simple_cost_since',disabled=whole,format='DD.MM.YYYY')
        st.caption('С этой даты обновляются и более поздние значения стоимости; предыдущая история сохраняется. Пустая ячейка не обнуляет текущую стоимость.')
    return date.min if whole else since


def _named(db,data):
    data['B']=str(data.get('B') or '').strip()
    row=db.execute('SELECT name FROM products WHERE sku=?',(data['B'],)).fetchone()
    if row and row[0]!=data['B']:data['name']=row[0]
    return data


def _capture(db,data,start,end,prepared=None):return model.capture(db,_named(db,copy.deepcopy(data)),start,end,prepared)


def _saved(message):
    st.session_state['_simple_notice']=message
    st.session_state['_simple_token']=st.session_state.get('_simple_token',0)+1
    st.rerun()


def latest_records(records):
    by_sku={}
    for record in records:by_sku[record['sku']]=record
    return list(by_sku.values())


def excel(db,since,start,end,records):
    with st.expander('Excel: загрузить или скачать'):
        st.download_button('Скачать шаблон мульти-артикул',multi_template_bytes(),file_name='unit-multi-template.xlsx',key='simple_template')
        st.caption('36 полей в порядке исходного шаблона. Выпадающие списки и справочник комиссий сохранены. Старые форматы можно загрузить для переноса данных.')
        upload=st.file_uploader('Файл с товарами',type=['xlsx'],key='simple_upload')
        if upload:
            try:
                scanned=files.scan(upload.getvalue());items=scanned['items'];orphans=scanned['orphans']
                st.dataframe(pd.DataFrame([multi.to_row(d) for _,d in items],columns=multi.headers()),hide_index=True,width='stretch')
                if orphans:
                    st.warning(f'Есть строки без артикула: {len(orphans)}. Они не будут записаны. Дополните их отдельно; остальные товары можно сохранить.')
                    st.dataframe(pd.DataFrame([{'Строка Excel':r['Строка Excel'],'Себестоимость, ₽':r.get('Себестоимость, ₽/шт.',r.get('Себестоимость, ₽'))} for r in orphans]),hide_index=True)
                    st.download_button('Скачать строки для дополнения',files.orphan_file(orphans),file_name='unit-need-article.xlsx',key='simple_orphans')
                if st.button(f'Сохранить {len(items)} товаров из файла',type='primary',key='simple_import'):
                    prepared=context(db,start,end)
                    known={r['id']:r for r in records};latest={r['sku']:r for r in latest_records(records)};merged=[]
                    for identifier,data in items:
                        prior=known.get(identifier) if identifier is not None else latest.get(data['B'])
                        full=copy.deepcopy(prior['data']) if prior else {};full.update(data)
                        if identifier is None and prior:identifier=prior['id']
                        merged.append((identifier,full))
                    store.save_many(db,[(i,_capture(db,d,start,end,prepared)) for i,d in merged],since)
                    _saved(f'Сохранено товаров: {len(items)}. Себестоимость обновлена с выбранной даты.'+(f' Без артикула осталось строк: {len(orphans)}.' if orphans else ''))
            except ValueError as exc:st.error(str(exc))
        if records:st.download_button('Выгрузить плановые параметры',multi_export_bytes(latest_records(records)),file_name='unit-multi-plans.xlsx',key='simple_export')


def _row_data(row,base=None):return multi.from_row(row,base)


def _table(db,records,start,end,since,token):
    selected=latest_records(records)
    rows=[{'_id':r['id'],**multi.to_row(r['data'])} for r in selected] or [{'_id':None,**{k:None for k in multi.headers()}}]
    frame=pd.DataFrame(rows)
    config={'_id':None,'Артикул':st.column_config.TextColumn()}
    for name in multi.headers()[1:]:
        if name in multi.choices():config[name]=st.column_config.SelectboxColumn(options=multi.choices()[name])
        else:
            frame[name]=pd.to_numeric(frame[name]).astype('float64')
            config[name]=st.column_config.NumberColumn(min_value=0.,max_value=99.99 if name=='Соинвест, %' else 100. if name in multi.PERCENT else None,format='%.2f')
    edited=st.data_editor(frame,num_rows='dynamic',hide_index=True,width='stretch',key='simple_grid_'+str(token),disabled=['_id'],column_config=config)
    by_id={r['id']:r for r in records};items=[];errors=[]
    for index,row in enumerate(edited.to_dict('records'),1):
        if multi.blank(row['Артикул']):
            if any(not multi.blank(row.get(k)) for k in multi.headers()[1:]):errors.append(f'Строка {index}: нужен артикул.')
            continue
        identifier=None if multi.blank(row['_id']) else int(row['_id'])
        try:items.append((identifier,_row_data(row,copy.deepcopy(by_id[identifier]['data']) if identifier in by_id else {})))
        except ValueError as exc:errors.append(f'Строка {index}: {exc}')
    if st.button('Сохранить планы товаров',key='simple_save_all',type='primary'):
        try:
            if errors:raise ValueError('\n'.join(errors))
            prepared=context(db,start,end)
            store.save_many(db,[(i,_capture(db,d,start,end,prepared)) for i,d in items],since)
            _saved(f'Сохранено планов: {len(items)}.')
        except ValueError as exc:st.error(str(exc))
    if items:
        summaries=[]
        for _,data in items:
            v=model.evaluate(data);buyer=model.buyer_price(data)
            summaries.append({'Артикул':data['B'],'Цена покупателя, ₽':float(buyer) if buyer is not None else None,
                'Плановый результат, ₽/шт.':float(v['values']['profit']) if v['values']['profit'] is not None else None,'Что уточнить':'; '.join(v['reasons'])})
        st.subheader('Плановые показатели');st.dataframe(pd.DataFrame(summaries),hide_index=True,width='stretch')


def page(db):
    st.header('Юнит-экономика')
    st.caption('Поля и варианты выбора соответствуют шаблону «Мульти-артикул». Цена покупателя рассчитывается автоматически; фактические списания доступны в «План / факт».')
    status=st.empty()
    if '_simple_notice' in st.session_state:status.success(st.session_state.pop('_simple_notice'))
    if '_simple_next_selected' in st.session_state:st.session_state['simple_selected']=st.session_state.pop('_simple_next_selected')
    records=store.list_scenarios(db)
    positions={r[0]:i for i,r in enumerate(db.execute('SELECT id FROM unit_scenarios ORDER BY updated,id'))}
    records.sort(key=lambda r:positions.get(r['id'],0));by_id={r['id']:r for r in records}
    start,end=period();since=cost_since()
    if end<start:st.error('Проверьте даты истории.');return
    if len(latest_records(records))<len(records):st.caption('Таблица и Excel содержат последний сохранённый вариант каждого артикула. Другие варианты доступны в карточке.')
    excel(db,since,start,end,records)
    mode=st.radio('Формат работы',['Один товар','Таблица товаров'],horizontal=True,key='simple_mode')
    token=st.session_state.get('_simple_token',0)
    if mode=='Таблица товаров':_table(db,records,start,end,since,token);return
    selected=st.selectbox('Сохранённый план',[None]+list(by_id),format_func=lambda i:'Новый товар' if i is None else by_id[i]['sku']+' · вариант '+str(i),key='simple_selected')
    data=copy.deepcopy(by_id[selected]['data']) if selected is not None else {}
    row=multi.to_row(data);prefix='simple_'+str(selected)+'_'+str(token)+'_'
    groups=[('Товар',0,9),('Упаковка и продвижение',9,17),('Расходы и документы',17,33),('Продажи и остатки',33,36)]
    for title,left,right in groups:
        with st.expander(title,expanded=left==0):
            cols=st.columns(3)
            for index,name in enumerate(multi.headers()[left:right]):
                widget=prefix+multi.CORE.get(name,'field_'+str(multi.headers().index(name)))
                value=row[name]
                with cols[index%3]:
                    if name=='Артикул':row[name]=st.text_input(name,value=value or '',key=widget)
                    elif name in multi.choices():
                        options=multi.choices()[name]
                        row[name]=st.selectbox(name,options,index=options.index(value) if value in options else None,key=widget)
                    else:
                        if widget not in st.session_state:st.session_state[widget]=float(value) if value is not None else None
                        row[name]=st.number_input(name,min_value=0.,max_value=99.99 if name=='Соинвест, %' else 100. if name in multi.PERCENT else None,value=None,key=widget)
    if multi.blank(row['Артикул']):
        st.info('Укажите артикул, чтобы сохранить товар.');return
    try:data=_row_data(row,data);buyer=model.buyer_price(data)
    except ValueError as exc:st.error(str(exc));return
    st.metric('Плановая цена покупателя',cash(buyer) if buyer is not None else 'Нет данных')
    if st.button('Сохранить план',type='primary',key='simple_save'):
        try:
            captured=_capture(db,data,start,end)
            identifier=store.save_many(db,[(None,captured)],since)[0] if selected is None else store.save(db,captured,selected,since)
            st.session_state['_simple_next_selected']=identifier;_saved('План сохранён. Исторические условия зафиксированы.')
        except ValueError as exc:st.error(str(exc))
    evaluated=model.evaluate(data)
    if evaluated['values']['profit'] is not None:st.metric('Плановый результат на штуку',cash(evaluated['values']['profit']))
    for reason in evaluated['reasons']:st.info(reason)
    if evaluated['basis'].get('start'):st.caption('План зафиксирован по истории '+evaluated['basis']['start']+' — '+evaluated['basis']['end']+'. '+evaluated['note'])
