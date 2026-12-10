"""Independent planning calculator, source-template cards and bulk table."""
from datetime import date
import copy
import pandas as pd
import streamlit as st
from . import unit_store as store,unit_simple_io as files,unit_multi as multi,unit_plan as model
from . import unit_plan_settings_ui as settings_ui,unit_plan_export as exporter,unit_plan_tariffs as tariffs
from .presentation import cash

@st.cache_data(show_spinner=False)
def multi_template_bytes():return files.template()

@st.cache_data(show_spinner=False,max_entries=8)
def multi_export_bytes(records):return exporter.export(records)

@st.cache_data(show_spinner=False,max_entries=8)
def live_export_bytes(data,cfg):return exporter.export([{'data':model.freeze(data,cfg)}])


def cost_since():
    with st.expander('Когда обновлять себестоимость'):
        whole=st.checkbox('Применить ко всей истории товара',key='simple_cost_all')
        since=st.date_input('Новая себестоимость действует с',store.today(),key='simple_cost_since',disabled=whole,format='DD.MM.YYYY')
        st.caption('С этой даты обновляются и более поздние значения стоимости; предыдущая история сохраняется. Пустая ячейка не обнуляет текущую стоимость.')
    return date.min if whole else since


def _capture(db,data,cfg):
    data=copy.deepcopy(data);data['B']=str(data.get('B') or '').strip()
    row=db.execute('SELECT name FROM products WHERE sku=?',(data['B'],)).fetchone()
    if row and row[0]!=data['B']:data['name']=row[0]
    return model.freeze(data,cfg)


def _saved(message):
    st.session_state['_simple_notice']=message
    st.session_state['_simple_token']=st.session_state.get('_simple_token',0)+1
    st.rerun()


def latest_records(records):
    by_sku={}
    for record in records:by_sku[record['sku']]=record
    return list(by_sku.values())


def excel(db,since,cfg,records):
    with st.expander('Excel: загрузить или скачать'):
        st.download_button('Скачать шаблон мульти-артикул',multi_template_bytes(),file_name='unit-multi-template.xlsx',key='simple_template')
        st.caption('Исходные 36 полей и пять списков сохранены. Выгрузка планов также содержит условия расчёта и оба P&L. Значения P&L — снимок, пересчёт выполняется в приложении.')
        upload=st.file_uploader('Файл с товарами',type=['xlsx'],key='simple_upload')
        if upload:
            try:
                scanned=files.scan(upload.getvalue());items=scanned['items'];orphans=scanned['orphans']
                st.dataframe(pd.DataFrame([multi.to_row(d) for _,d in items],columns=multi.headers()),hide_index=True,width='stretch')
                if any('_plan_settings' in d for _,d in items):st.caption('В файле есть условия планов: при загрузке используются они. Для остальных строк — текущие условия калькулятора.')
                if orphans:
                    st.warning(f'Есть строки без артикула: {len(orphans)}. Они не будут записаны. Дополните их отдельно; остальные товары можно сохранить.')
                    st.download_button('Скачать строки для дополнения',files.orphan_file(orphans),file_name='unit-need-article.xlsx',key='simple_orphans')
                if st.button(f'Сохранить {len(items)} товаров из файла',type='primary',key='simple_import'):
                    known={r['id']:r for r in records};latest={r['sku']:r for r in latest_records(records)};merged=[]
                    for identifier,data in items:
                        prior=known.get(identifier) if identifier is not None else latest.get(data['B'])
                        full=copy.deepcopy(prior['data']) if prior else {};full.update(data)
                        if identifier is None and prior:identifier=prior['id']
                        merged.append((identifier,_capture(db,full,data.get('_plan_settings') or cfg)))
                    store.save_many(db,merged,since)
                    _saved(f'Сохранено товаров: {len(items)}. Себестоимость обновлена с выбранной даты.'+(f' Без артикула осталось строк: {len(orphans)}.' if orphans else ''))
            except ValueError as exc:st.error(str(exc))
        if records:st.download_button('Выгрузить юнит-экономику в Excel',multi_export_bytes(latest_records(records)),file_name='unit-multi-plans.xlsx',key='simple_export')


def _pnl(result):
    values=result['values'];price=values['revenue']
    frame=pd.DataFrame([{'Статья':label,'₽':cash(values.get(key)) if values.get(key) is not None else 'Нет данных',
        '% от предельной цены':f'{(abs(values[key]) if key in model.EXPENSE_KEYS or key in ("logistics_total","expense_total","vat","tax") else values[key])/price*100:.1f}%' if values.get(key) is not None and price else 'Нет данных'} for key,label in model.LABELS.items()])
    def style(row):
        key=list(model.LABELS)[row.name]
        if key=='profit':return ['font-weight: bold; color: #008570']*len(row)
        if key in model.TOTALS:return ['font-weight: bold; background-color: #edf2ff']*len(row)
        return ['']*len(row)
    st.subheader('P&L на единицу товара')
    st.dataframe(frame.style.apply(style,axis=1),hide_index=True,width='stretch',height=850,key='plan_pnl')
    st.caption('План до зачёта соинвеста, на одну выкупленную штуку. Подытоги логистики и расходов повторно не вычитаются. Приёмка уже включена в общую логистику.')
    cv=result.get('meta',{}).get('coinvest')
    if cv:
        with st.expander('Зачёт соинвеста и ожидаемые списания'):
            st.write('Цена покупателя: '+cash(result['settled']['revenue']))
            st.write('Соинвест: '+cash(cv['coinvest'])+' · Ожидаемая выплата / премия: '+cash(cv['premium']))
            if result['meta']['settings']['coinvest_mode']=='new':st.write('Плановый Кр: '+f"{cv['kr']*100:.2f}%"+' · Уменьшение стоимости услуг: '+cash(cv['service_offset']))
            st.caption('Кр рассчитан как для отдельного товара. Фактический коэффициент кабинета может отличаться. Новый порядок — предварительная модель; выплаты и корректировки факта берутся из начислений без придуманного распределения.')
            st.dataframe(pd.DataFrame([{'Статья':'Цена покупателя' if k=='revenue' else label,'Ожидается, ₽':cash(result['settled'].get(k)) if result['settled'].get(k) is not None else 'Нет данных'} for k,label in model.LABELS.items()]),hide_index=True,width='stretch')
    if result['metrics']:
        columns=st.columns(3)
        for i,(key,label) in enumerate([('margin','Маржа'),('roi','ROI'),('profit_month','Прибыль в месяц'),('turnover_weeks','Оборачиваемость, недель'),('money_stock','Денег в товаре'),('roi_year','ROI годовых'),('profit_batch','Прибыль с партии')]):
            value=result['metrics'].get(key)
            columns[i%3].metric(label,'Нет данных' if value is None else f'{value:.2f}%' if key in ('margin','roi','roi_year') else f'{value:.2f}' if key=='turnover_weeks' else cash(value))
    if result['reasons']:
        with st.expander('Что заполнить для полного расчёта',expanded=True):
            for reason in result['reasons']:st.write(reason)


def _table(db,records,cfg,since,token):
    apply=st.checkbox('Применить текущие общие условия ко всем строкам',False,key='plan_apply_conditions')
    selected=latest_records(records)
    rows=[{'_id':r['id'],**multi.to_row(r['data']),'Хранение, ₽/мес':(r['data'].get('_plan_extras') or {}).get('storage_month')} for r in selected] or [{'_id':None,**{k:None for k in multi.headers()},'Хранение, ₽/мес':None}]
    frame=pd.DataFrame(rows);config={'_id':None,'Артикул':st.column_config.TextColumn()}
    for name in multi.headers()[1:]:
        if name in multi.choices():config[name]=st.column_config.SelectboxColumn(options=multi.choices()[name])
        else:
            frame[name]=pd.to_numeric(frame[name]).astype('float64')
            config[name]=st.column_config.NumberColumn(min_value=0.,max_value=99.99 if name=='Соинвест, %' else 100. if name in multi.PERCENT else None,format='%.2f')
    frame['Хранение, ₽/мес']=pd.to_numeric(frame['Хранение, ₽/мес']).astype('float64')
    config['Хранение, ₽/мес']=st.column_config.NumberColumn(min_value=0.,format='%.2f')
    edited=st.data_editor(frame,num_rows='dynamic',hide_index=True,width='stretch',key='simple_grid_'+str(token),disabled=['_id'],column_config=config)
    by_id={r['id']:r for r in records};items=[];errors=[];summaries=[]
    for index,row in enumerate(edited.to_dict('records'),1):
        if multi.blank(row['Артикул']):
            if any(not multi.blank(row.get(k)) for k in multi.headers()[1:]+['Хранение, ₽/мес']):errors.append(f'Строка {index}: нужен артикул.')
            continue
        identifier=None if multi.blank(row['_id']) else int(row['_id'])
        try:
            data=multi.from_row(row,copy.deepcopy(by_id[identifier]['data']) if identifier in by_id else {})
            data.setdefault('_plan_extras',{})['storage_month']=None if multi.blank(row.get('Хранение, ₽/мес')) else float(row['Хранение, ₽/мес'])
            conditions=cfg if apply else data.get('_plan_settings') or cfg
            result=model.evaluate(data,conditions);items.append((identifier,data,conditions))
            summaries.append({'Артикул':data['B'],**{label:float(result['values'][k]) if result['values'][k] is not None else None for k,label in model.LABELS.items()},'Что уточнить':'; '.join(result['reasons'])})
        except ValueError as exc:errors.append(f'Строка {index}: {exc}')
    if st.button('Сохранить планы товаров',key='simple_save_all',type='primary'):
        try:
            if errors:raise ValueError('\n'.join(errors))
            store.save_many(db,[(i,_capture(db,d,c)) for i,d,c in items],since);_saved(f'Сохранено планов: {len(items)}.')
        except ValueError as exc:st.error(str(exc))
    if summaries:st.subheader('Плановые показатели');st.dataframe(pd.DataFrame(summaries),hide_index=True,width='stretch')


def page(db):
    st.header('Юнит-экономика')
    st.caption('Самостоятельный плановый расчёт по параметрам и тарифам. История продаж не используется. В «План / факт» сравниваются ожидаемые и реальные списания после зачёта соинвеста.')
    status=st.empty()
    if '_simple_notice' in st.session_state:status.success(st.session_state.pop('_simple_notice'))
    if '_simple_next_selected' in st.session_state:st.session_state['simple_selected']=st.session_state.pop('_simple_next_selected')
    records=store.list_scenarios(db);positions={r[0]:i for i,r in enumerate(db.execute('SELECT id FROM unit_scenarios ORDER BY updated,id'))}
    records.sort(key=lambda r:positions.get(r['id'],0));by_id={r['id']:r for r in records}
    variants_notice=st.empty()
    if len(latest_records(records))<len(records):variants_notice.caption('Таблица и Excel показывают последний сохранённый вариант артикула. Другие варианты доступны в карточке и «План / факт».')
    mode=st.radio('Формат работы',['Один товар','Таблица товаров'],horizontal=True,key='simple_mode')
    selected=st.selectbox('Сохранённый план',[None]+list(by_id),format_func=lambda i:'Новый товар' if i is None else by_id[i]['sku']+' · вариант '+str(i),key='simple_selected') if mode=='Один товар' else None
    token=st.session_state.get('_simple_token',0);data=copy.deepcopy(by_id[selected]['data']) if selected is not None else {}
    initial=settings_ui.defaults(db);initial.update(st.session_state.get('_plan_working_cfg') or {});initial.update(data.get('_plan_settings') or {})
    cfg=settings_ui.settings(db,initial,'plan_cfg_'+str(selected)+'_'+str(token)+'_')
    st.session_state['_plan_working_cfg']=copy.deepcopy(cfg)
    try:model.validate_settings(cfg)
    except ValueError as exc:st.error(str(exc));return
    since=cost_since();excel(db,since,cfg,records)
    if mode=='Таблица товаров':_table(db,records,cfg,since,token);return
    if data and data.get('_plan_model')!=model.MODEL:st.info('Это прежний план. Сохраните его после заполнения тарифных условий: новый расчёт не использует историю продаж.')
    row=multi.to_row(data);prefix='simple_'+str(selected)+'_'+str(token)+'_'
    groups=[('Товар',0,9),('Упаковка и продвижение',9,17),('Расходы и документы',17,33),('Продажи и остатки',33,36)]
    for title,left,right in groups:
        with st.expander(title,expanded=left==0):
            cols=st.columns(3)
            for index,name in enumerate(multi.headers()[left:right]):
                widget=prefix+multi.CORE.get(name,'field_'+str(multi.headers().index(name)));value=row[name]
                with cols[index%3]:
                    if name=='Артикул':row[name]=st.text_input(name,value=value or '',key=widget)
                    elif name in multi.choices():
                        options=multi.choices()[name];row[name]=st.selectbox(name,options,index=options.index(value) if value in options else None,key=widget)
                    else:
                        if widget not in st.session_state:st.session_state[widget]=float(value) if value is not None else None
                        row[name]=st.number_input(name,min_value=0.,max_value=99.99 if name=='Соинвест, %' else 100. if name in multi.PERCENT else None,value=None,key=widget)
    with st.expander('Комиссия по категории и хранение'):
        method=st.radio('Источник комиссии',['Введённый процент','Категория Ozon'],index=1 if cfg.get('category') else 0,horizontal=True,key=prefix+'comm_source')
        if method=='Категория Ozon':
            query=st.text_input('Поиск категории (от 3 букв)',key=prefix+'cat_search')
            cats=[name for name,_ in tariffs.categories() if len(query.strip())>=3 and query.casefold() in name.casefold()][:100]
            if cfg.get('category') and cfg['category'] not in cats:cats.insert(0,cfg['category'])
            cfg['category']=st.selectbox('Категория товара',cats,index=cats.index(cfg['category']) if cfg.get('category') in cats else None,key=prefix+'category')
        else:cfg['category']=None
        st.caption('Хранение здесь относится к Ozon. Аренду собственного склада включайте в прочие расходы артикула.')
        extras=copy.deepcopy(data.get('_plan_extras') or {})
        if prefix+'storage' not in st.session_state:st.session_state[prefix+'storage']=float(extras['storage_month']) if extras.get('storage_month') is not None else None
        extras['storage_month']=st.number_input('Хранение, ₽/мес',min_value=0.,value=None,key=prefix+'storage')
        data['_plan_extras']=extras
    if multi.blank(row['Артикул']):st.info('Укажите артикул, чтобы сохранить товар.');return
    try:data=multi.from_row(row,data);evaluated=model.evaluate(data,cfg)
    except ValueError as exc:st.error(str(exc));return
    buyer=evaluated.get('meta',{}).get('buyer');st.metric('Плановая цена покупателя',cash(buyer) if buyer is not None else 'Нет данных')
    save_clicked=st.button('Сохранить план',type='primary',key='simple_save')
    copy_clicked=st.button('Сохранить отдельный вариант',key='plan_copy')
    if save_clicked or copy_clicked:
        try:
            captured=_capture(db,data,cfg)
            identifier=store.save(db,captured,None,since) if copy_clicked else store.save_many(db,[(None,captured)],since)[0] if selected is None else store.save(db,captured,selected,since)
            st.session_state['_simple_next_selected']=identifier;_saved('План сохранён. Параметры, тарифы и результат зафиксированы.')
        except ValueError as exc:st.error(str(exc))
    _pnl(evaluated)
    st.download_button('Скачать расчёт этого товара',live_export_bytes(data,cfg),file_name='unit-plan.xlsx',key='plan_single_export')
