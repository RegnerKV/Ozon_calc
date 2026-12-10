"""Four manual inputs, optional assumptions, and historical Ozon estimates."""
from datetime import date,timedelta
import copy
import pandas as pd
import streamlit as st
from . import unit_store as store,unit_simple as model,unit_simple_io as files
from .unit_actual import LABELS,EXPENSE,context
from .presentation import cash


@st.cache_data(show_spinner=False)
def blank_template():return files.template()


def period():
    end=store.today().replace(day=1)-timedelta(days=1)
    with st.expander('Условия плана из Ozon'):
        a,b=st.columns(2)
        start=a.date_input('История с',end.replace(day=1),key='simple_history_start',format='DD.MM.YYYY')
        finish=b.date_input('История по',end,key='simple_history_end',format='DD.MM.YYYY')
        st.caption('Удержания оцениваются только по этому артикулу. Сохранение фиксирует период и суммы; просмотр факта их не меняет. Общие расходы магазина требуют отдельного планового предположения.')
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


def excel(db,since,start,end,records):
    with st.expander('Excel: загрузить или скачать'):
        st.download_button('Скачать простой шаблон',blank_template(),file_name='unit-template-simple.xlsx',key='simple_template')
        st.caption('Всего 4 столбца. Старый подробный формат и шаблон мульти-артикул тоже поддерживаются; дополнительные поля сохраняются.')
        upload=st.file_uploader('Файл с товарами',type=['xlsx'],key='simple_upload')
        if upload:
            try:
                scanned=files.scan(upload.getvalue());items=scanned['items'];orphans=scanned['orphans']
                st.dataframe(pd.DataFrame([{model.MANUAL[k]:d.get(k)*100 if k=='I' and d.get(k) is not None else d.get(k) for k in model.MANUAL} for _,d in items]),hide_index=True,width='stretch')
                if orphans:
                    st.warning(f'Есть строки без артикула: {len(orphans)}. Они не будут записаны. Дополните их отдельно; остальные товары можно сохранить.')
                    st.dataframe(pd.DataFrame([{'Строка Excel':r['Строка Excel'],'Себестоимость, ₽':r.get('Себестоимость, ₽/шт.',r.get('Себестоимость, ₽'))} for r in orphans]),hide_index=True)
                    st.download_button('Скачать строки для дополнения',files.orphan_file(orphans),file_name='unit-need-article.xlsx',key='simple_orphans')
                if st.button(f'Сохранить {len(items)} товаров из файла',type='primary',key='simple_import'):
                    prepared=context(db,start,end)
                    known={r['id']:r for r in records};merged=[]
                    for identifier,data in items:
                        prior=known.get(identifier)
                        if prior is None:
                            matches=[r for r in records if r['sku']==data['B']]
                            prior=matches[0] if len(matches)==1 else None
                        full=copy.deepcopy(prior['data']) if prior else {}
                        full.update(data);merged.append((identifier,full))
                    planned=[(i,_capture(db,d,start,end,prepared)) for i,d in merged]
                    store.save_many(db,planned,since)
                    _saved(f'Сохранено товаров: {len(items)}. Себестоимость обновлена с выбранной даты.'+(f' Без артикула осталось строк: {len(orphans)}.' if orphans else ''))
            except ValueError as exc:st.error(str(exc))
        if records:st.download_button('Выгрузить плановые параметры',files.template(records),file_name='unit-plans.xlsx',key='simple_export')


def _rows(records):
    rows=[]
    for r in records:
        d=model.parameters(r['data']);price=model.buyer_price(d)
        rows.append({'_id':r['id'],**{model.MANUAL[k]:d.get(k)*100 if k=='I' and d.get(k) is not None else d.get(k) for k in model.MANUAL},'Цена покупателя, ₽':float(price) if price is not None else None})
    return rows


def page(db):
    st.header('Юнит-экономика')
    st.caption('Введите цену до соинвеста, соинвест и себестоимость. Цена покупателя рассчитывается автоматически; название и исторические удержания подставляются из данных магазина.')
    status=st.empty()
    if '_simple_notice' in st.session_state:status.success(st.session_state.pop('_simple_notice'))
    if '_simple_next_selected' in st.session_state:st.session_state['simple_selected']=st.session_state.pop('_simple_next_selected')
    records=store.list_scenarios(db);by_id={r['id']:r for r in records}
    start,end=period();since=cost_since()
    if end<start:st.error('Проверьте даты истории.');return
    excel(db,since,start,end,records)
    mode=st.radio('Формат работы',['Один товар','Таблица товаров'],horizontal=True,key='simple_mode')
    token=st.session_state.get('_simple_token',0)
    if mode=='Таблица товаров':
        rows=_rows(records) or [{'_id':None,**{v:None for v in model.MANUAL.values()},'Цена покупателя, ₽':None}]
        frame=pd.DataFrame(rows).drop(columns=['Цена покупателя, ₽'])
        for name in ('_id','Предельная цена, ₽','Соинвест, %','Себестоимость, ₽'):frame[name]=pd.to_numeric(frame[name]).astype('float64')
        edited=st.data_editor(frame,num_rows='dynamic',hide_index=True,width='stretch',key='simple_grid_'+str(token),disabled=['_id'],column_config={
            '_id':None,'Артикул':st.column_config.TextColumn(),
            'Соинвест, %':st.column_config.NumberColumn(min_value=0.,max_value=99.99),
            'Предельная цена, ₽':st.column_config.NumberColumn(min_value=.01),
            'Себестоимость, ₽':st.column_config.NumberColumn(min_value=0.,format='%.2f')})
        items=[];errors=[]
        for index,row in enumerate(edited.to_dict('records'),1):
            if pd.isna(row['Артикул']) or not str(row['Артикул']).strip():
                if any(not pd.isna(row[k]) for k in ('Предельная цена, ₽','Себестоимость, ₽')):errors.append(f'Строка {index}: нужен артикул.')
                continue
            identifier=None if pd.isna(row['_id']) else int(row['_id'])
            data=copy.deepcopy(by_id[identifier]['data']) if identifier in by_id else {}
            for k,label in model.MANUAL.items():
                v=row[label];data[k]=None if pd.isna(v) else str(v).strip() if k=='B' else float(v)/100 if k=='I' else float(v)
            try:model.buyer_price(data)
            except ValueError as exc:errors.append(f'Строка {index}: {exc}')
            items.append((identifier,data))
        if st.button('Сохранить планы товаров',key='simple_save_all',type='primary'):
            try:
                if errors:raise ValueError('\n'.join(errors))
                prepared=context(db,start,end)
                store.save_many(db,[(i,_capture(db,d,start,end,prepared)) for i,d in items],since)
                _saved(f'Сохранено планов: {len(items)}.')
            except ValueError as exc:st.error(str(exc))
        if items:
            st.subheader('Плановые показатели')
            summaries=[]
            for identifier,data in items:
                v=model.evaluate(data);buyer=model.buyer_price(data)
                summaries.append({'Артикул':data['B'],'Цена покупателя, ₽':float(buyer) if buyer is not None else None,
                    'Плановый результат, ₽/шт.':float(v['values']['profit']) if v['values']['profit'] is not None else None,
                    'Что уточнить':'; '.join(v['reasons'])})
            st.dataframe(pd.DataFrame(summaries),hide_index=True,width='stretch')
        return
    selected=st.selectbox('Сохранённый план',[None]+list(by_id),format_func=lambda i:'Новый товар' if i is None else by_id[i]['sku']+' · вариант '+str(i),key='simple_selected')
    data=model.parameters(copy.deepcopy(by_id[selected]['data'])) if selected is not None else {}
    prefix='simple_'+str(selected)+'_'+str(token)+'_'
    data['B']=st.text_input('Артикул',value=data.get('B',''),key=prefix+'B')
    a,b,c=st.columns(3)
    for target,key in zip((a,b,c),('N','I','P')):
        widget=prefix+key;value=data.get(key)
        if widget not in st.session_state:st.session_state[widget]=float(value)*100 if key=='I' and value is not None else float(value) if value is not None else None
        value=target.number_input(model.MANUAL[key],min_value=0.,max_value=99.99 if key=='I' else None,value=None,key=widget)
        data[key]=value/100 if key=='I' and value is not None else value
    try:buyer=model.buyer_price(data)
    except ValueError as exc:st.error(str(exc));return
    st.metric('Плановая цена покупателя',cash(buyer) if buyer is not None else 'Нет данных')
    with st.expander('Дополнительные плановые предположения'):
        st.caption('Пустое ручное поле использует сохранённую оценку из Ozon. Укажите полную сумму статьи на одну проданную штуку. Эти значения не меняют фактические списания.')
        keys=[k for k in LABELS if k not in ('revenue','profit','costs','tax')]
        override=data.get('_unit_overrides') or {};basis=data.get('_unit_basis') or {}
        rows=[{'_key':k,'Статья':LABELS[k],'План вручную, ₽/шт.':override.get(k)} for k in keys]
        overrides=st.data_editor(pd.DataFrame(rows),hide_index=True,width='stretch',key=prefix+'overrides',disabled=['_key','Статья'],column_config={'_key':None,'План вручную, ₽/шт.':st.column_config.NumberColumn(min_value=0.)})
        data['_unit_overrides']={r['_key']:None if pd.isna(r['План вручную, ₽/шт.']) else float(r['План вручную, ₽/шт.']) for r in overrides.to_dict('records')}
    if st.button('Сохранить план',type='primary',key='simple_save'):
        try:
            if not data['B'].strip():raise ValueError('Укажите артикул.')
            captured=_capture(db,data,start,end)
            identifier=store.save_many(db,[(None,captured)],since)[0] if selected is None else store.save(db,captured,selected,since)
            st.session_state['_simple_next_selected']=identifier
            _saved('План сохранён. Исторические условия зафиксированы.')
        except ValueError as exc:st.error(str(exc))
    evaluated=model.evaluate(data)
    if evaluated['values']['profit'] is not None:st.metric('Плановый результат на штуку',cash(evaluated['values']['profit']))
    for reason in evaluated['reasons']:st.info(reason)
    if evaluated['basis'].get('start'):st.caption('План зафиксирован по истории '+evaluated['basis']['start']+' — '+evaluated['basis']['end']+'. '+evaluated['note'])
