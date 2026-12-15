"""Forecast is shown beside actuals, and never replaces them."""
import pandas as pd
import streamlit as st
from .open_order_forecast import report,NOTE,COST_NOTE
from .presentation import cash,units
from .kpi import metric


def panel(db,start,end):
    result=report(db,start,end)
    if '_forecast_inputs_notice' in st.session_state:st.success(st.session_state.pop('_forecast_inputs_notice'))
    st.subheader('Если все оставшиеся товары выкупят')
    left,middle,right=st.columns(3)
    metric(left,'open_forecast_total','Прогноз прибыли при 100% выкупе',cash(result['total']) if result['total'] is not None else 'Недостаточно данных')
    partial=result['total'] is None and result['partial_addition'] is not None
    metric(middle,'open_forecast_addition','Изменение по рассчитанной части' if partial else 'Ожидаемое изменение прибыли',cash(result['partial_addition'] if partial else result['addition']) if partial or result['addition'] is not None else 'Нет полного расчёта')
    metric(right,'open_forecast_pending','Осталось выкупить / учесть, шт.',units(result['pending_units']) if result['pending_units'] is not None else 'Нет данных')
    if result['fact'] is not None:st.caption('Учтённая прибыль в основе прогноза: '+cash(result['fact'])+'.')
    st.caption(NOTE)
    if result['pending_units'] is not None:
        text=f"Рассчитано {result['covered_units']} из {result['pending_units']} оставшихся единиц."
        if result['total'] is None:st.info(text+' Полный итог не подставляется суммой только известных товаров.')
        else:st.caption(text)
    from .forecast_inputs_ui import editor
    editor(db,result,end)
    with st.expander('Заказы, маршруты и условия прогноза',expanded=result['total'] is None):
        st.caption(COST_NOTE)
        st.caption('Прибыль строки — отдельная оценка результата этих единиц после налогового резерва. Итог учитывает уже проведённые суммы и общий резерв магазина, поэтому это не простая сумма строк таблицы.')
        for reason in result['reasons']:st.write(reason)
        if result['partial_addition'] is not None and result['total'] is None:st.write('Изменение только по рассчитанной части: '+cash(result['partial_addition']))
        if result['rows']:
            frame=pd.DataFrame(result['rows'])
            for column in ('Прибыль при выкупе, ₽ (оценка)','Откуда','Куда'):
                if column not in frame:frame[column]=None
            first=[c for c in ('Артикул','К выкупу, шт.','Прибыль при выкупе, ₽ (оценка)','Откуда','Куда','Отправление','Что проверить') if c in frame]
            frame=frame[first+[c for c in frame if c not in first]]
            for column in frame:
                frame[column]=frame[column].map(lambda v: 'Нет данных' if pd.isna(v) else cash(v) if '₽' in column else str(int(v)) if column=='К выкупу, шт.' else str(v))
            st.dataframe(frame,hide_index=True,width='stretch',key='open_forecast_orders')
