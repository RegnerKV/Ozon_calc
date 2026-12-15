"""One shared FBS condition plus only genuinely missing product parameters."""
import json
import pandas as pd
import streamlit as st
from . import forecast_inputs as inputs,unit_multi as fields
from .core import get_setting


def editor(db,result,end):
    options=inputs.load(db);plans={};needed=[]
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='unit_scenarios'").fetchone():
        for r in db.execute('SELECT sku,payload FROM unit_scenarios ORDER BY updated,id'):plans[r[0]]=json.loads(r[1])
    for article in dict.fromkeys(r['Артикул'] for r in result['rows']):
        data=plans.get(article);resolved,_=inputs.profile(db,{'forecast_order_day':str(end),'schema':'fbs'},{'offer_id':article},data)
        row=fields.to_row(resolved)
        explanation=' '.join(r.get('Что проверить','') for r in result['rows'] if r['Артикул']==article).casefold()
        financial_missing=any(word in explanation for word in ('цены','соинвеста','комиссию','комиссии'))
        if all(row.get(k) is not None for k in ('Объём, л','Вес, кг')) and not financial_missing and article not in options.get('products',{}):continue
        needed.append({'Артикул':article,**{label:options.get('products',{}).get(article,{}).get(key) for label,key in inputs.PARAMS.items()}})
    with st.expander('Параметры прогноза: FBS и недостающие данные товаров',expanded=any('точку сдачи FBS' in r.get('Что проверить','') for r in result['rows'])):
        st.caption('Вы подтвердили сдачу FBS в ПВЗ / ППЗ: этот вариант применяется по умолчанию для незаполненных планов. Индивидуальные настройки сохраняются; общий вариант можно изменить здесь.')
        saved_defaults={}
        try:saved_defaults=json.loads(get_setting(db,'unit_plan_defaults','{}'))
        except (ValueError,TypeError):pass
        with st.form('forecast_input_form'):
            approximate=st.checkbox('Приближённо считать выкуп Ozon по обычной модели',value=options.get('approximate_buyout',True),key='forecast_approximate_buyout',help='Условный сценарий обычных удержаний; особые условия выкупа Ozon не подтверждены. Можно отключить и оставить такие строки без расчёта.')
            extra_unit=st.number_input('Прочие расходы на изделие, ₽ — только если нет истории продаж',min_value=0.,value=float(options['extra_unit']) if options.get('extra_unit') is not None else None,key='forecast_extra_unit',help='Оставьте пустым, чтобы использовать средние начисления. Значение 0 — явное подтверждение отсутствия дополнительных расходов.')
            points=[None]+list(inputs.POINTS)
            point=st.selectbox('Точка сдачи FBS для незаполненных планов',points,index=points.index(options.get('fbs_point')) if options.get('fbs_point') in points else 0,format_func=lambda x:inputs.POINTS.get(x,'Не указана'),key='forecast_fbs_point')
            a,b=st.columns(2)
            acquiring=a.number_input('Эквайринг для товаров без юнитки, %',0.,100.,float(options.get('acquiring_pct',saved_defaults.get('acquiring_pct',1.))),key='forecast_acquiring')
            lastmile=b.number_input('Доставка до выдачи для товаров без юнитки, %',0.,100.,float(options.get('lastmile_pct',saved_defaults.get('lastmile_pct',.7))),key='forecast_lastmile')
            edited=needed
            if needed:
                st.caption('Отдельная юнитка для этих артикулов не обязательна. Габариты загружаются обычным «Обновить». Заполните здесь только недостающие параметры, указанные в причинах; известные цены и комиссии берутся из заказа. Эти правки не меняют себестоимость и плановую юнитку.')
                frame=pd.DataFrame(needed)
                for name in inputs.PARAMS:frame[name]=pd.to_numeric(frame[name]).astype('float64')
                edited=st.data_editor(frame,hide_index=True,width='stretch',disabled=['Артикул'],column_config={c:st.column_config.NumberColumn(min_value=0.,format='%.3f' if c in ('Объём, л','Вес, кг') else '%.2f') for c in inputs.PARAMS},key='forecast_missing_params').to_dict('records')
            submitted=st.form_submit_button('Сохранить параметры прогноза',type='primary')
        if submitted:
            try:
                inputs.save(db,{'fbs_point':point,'acquiring_pct':acquiring,'lastmile_pct':lastmile,'approximate_buyout':approximate,'extra_unit':extra_unit},edited)
                st.session_state['_forecast_inputs_notice']='Параметры прогноза сохранены. Фактические данные и юнитка не изменены.'
                st.rerun()
            except ValueError as exc:st.error(str(exc))
        if get_setting(db,'open_forecast_dimensions_error'):st.caption(get_setting(db,'open_forecast_dimensions_error'))
