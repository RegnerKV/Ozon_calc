"""Mass entry, mass review and Excel roundtrip for UNIT scenarios."""
import streamlit as st
from . import unit_io as io,unit_store as store
from .unit_inputs import defaults,BOOLS,PERCENTS
from .unit_economics import reference


@st.cache_data(show_spinner=False)
def template_bytes():return io.template()


@st.cache_data(show_spinner=False,max_entries=8)
def export_bytes(records,mode='Всего'):return io.export_many(records,mode)


def _saved(count):
    st.session_state['_unit_saved']=f'Сохранено товаров / сценариев: {count}. Указанная себестоимость обновлена в «Товарах».'
    st.session_state['_unit_bulk_token']=st.session_state.get('_unit_bulk_token',0)+1
    st.rerun()


def review(records,mode,key):
    frame=io.results(records,mode)
    if frame.empty:return
    st.dataframe(frame,hide_index=True,width='stretch',key=key+'_result',column_config={
        name:st.column_config.NumberColumn(format='%.2f') for name in io.RESULTS.values()})
    st.download_button('Выгрузить юнит-экономику в Excel',export_bytes(records,mode),file_name='unit-economics-all.xlsx',mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',key=key+'_export')


def excel_panel(db,since):
    with st.expander('Excel: шаблон, загрузка и выгрузка'):
        st.download_button('Скачать Excel-шаблон',template_bytes(),file_name='unit-economics-template.xlsx',mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',key='unit_template')
        st.caption('Один товар — одна строка листа «Товары». Проценты: 7 означает 7%. Заполните артикулы, параметры и кластеры; справка находится в файле. Повторная загрузка обновляет товары по артикулу или № сценария.')
        upload=st.file_uploader('Заполненный шаблон юнит-экономики',type=['xlsx'],key='unit_import_file')
        if upload is not None:
            try:
                items=io.read_excel(upload.getvalue())
                preview=[{'id':i,'data':d} for i,d in items]
                st.write(f'К загрузке: {len(preview)} товаров / сценариев. Себестоимость действует с {since:%d.%m.%Y}.')
                st.dataframe(io.results(preview),hide_index=True,width='stretch',key='unit_import_preview')
                if st.button('Загрузить товары из Excel',type='primary',key='unit_import_save'):
                    identifiers=store.save_many(db,items,since)
                    _saved(len(identifiers))
            except ValueError as exc:st.error(str(exc))
        records=store.list_scenarios(db)
        if records:
            st.download_button('Выгрузить все сохранённые товары в Excel',export_bytes(records),file_name='unit-economics-all.xlsx',mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',key='unit_all_export')


def table_page(db,since):
    st.subheader('Таблица товаров')
    st.caption('Добавляйте строки и вставляйте ячейки из Excel. Все параметры доступны при прокрутке вправо. Кластеры перечисляются через точку с запятой; начальные доли спроса — пример из шаблона. Удаление сценария доступно в карточке товара.')
    records=store.list_scenarios(db)
    frame=io.table(records or [{'data':defaults()}]);preset=io.to_row(defaults())
    config={io.ID:st.column_config.NumberColumn(format='%d')}
    for key in io.FIELDS:
        name=io.label(key);default=preset.get(name)
        if key in io.TEXT:config[name]=st.column_config.TextColumn(default=default)
        elif key in BOOLS:config[name]=st.column_config.CheckboxColumn(default=default)
        else:config[name]=st.column_config.NumberColumn(min_value=0.,max_value=100. if key in PERCENTS else None,default=default,format='%.2f',step=.01)
    for name in io.LISTS.values():config[name]=st.column_config.TextColumn(default=preset.get(name))
    for cluster in reference()['clusters']:
        name=io.weight_label(cluster)
        config[name]=st.column_config.NumberColumn(min_value=0.,max_value=100.,default=preset[name],format='%.2f')
    token=st.session_state.get('_unit_bulk_token',0)
    edited=st.data_editor(frame,num_rows='dynamic',hide_index=True,width='stretch',height=480,disabled=[io.ID],column_config=config,key='unit_bulk_editor_'+str(token))
    save=st.button('Сохранить таблицу товаров',type='primary',key='unit_bulk_save')
    try:items=io.from_rows(edited.to_dict('records'))
    except ValueError as exc:
        (st.error if save else st.info)(str(exc));return
    if save:
        try:_saved(len(store.save_many(db,items,since)))
        except ValueError as exc:st.error(str(exc))
    st.subheader('Юнит-экономика по всем товарам')
    st.caption('Расчёт обновляется по текущим ячейкам. Чтобы сохранить изменения и обновить себестоимость в «Товарах», нажмите «Сохранить таблицу товаров». Пустые результаты сопровождаются причиной.')
    mode=st.selectbox('Режим массового расчёта',['Всего','На заказ','На продажу'],key='unit_bulk_mode')
    options=list(dict.fromkeys(d['B'] for _,d in items))
    selected=st.multiselect('Показать артикулы',options,key='unit_bulk_filter',help='Без выбора показываются все товары.')
    preview=[{'id':i,'data':d} for i,d in items if not selected or d['B'] in selected]
    review(preview,mode,'unit_bulk')
