"""Two independent monetary KPIs; partial totals remain visible."""
import pandas as pd
import streamlit as st
from .ordered_amounts import report
from .presentation import cash
from .kpi import metric


def panel(db,start,end):
    result=report(db,start,end)
    a,b=st.columns(2)
    metric(a,'ordered_amount_low','Сумма заказов: до 300 ₽ включительно',cash(result['low']))
    metric(b,'ordered_amount_high','Сумма заказов: свыше 300 ₽',cash(result['high']))
    st.caption('Группа — по цене покупателя за одну штуку после соинвеста; сумма — цена × количество. Включая недоставленные и отменённые товары, как в «Заказано, шт.».')
    if result['estimated']:st.info('Есть оценочные суммы: для '+str(result['estimated'])+' шт. использовано 50% предельной цены вместо отсутствующей рублёвой цены покупателя.')
    if not result['complete']:st.warning('Это не все заказы: показана только собранная сумма. Учтено '+str(result['priced'])+' из '+str(result['quantity'])+' шт. в доступном составе; часть периода, отправлений или цен может отсутствовать.')
    if result['rows'] or result['notes']:
        with st.expander('Состав суммы заказов и оценочные цены'):
            for note in result['notes']:st.caption(note)
            if result['rows']:
                frame=pd.DataFrame(result['rows'])
                for name in ('Цена покупателя / оценка, ₽','Сумма, ₽'):frame[name]=frame[name].map(lambda v:cash(v) if v is not None else 'Не учтено')
                frame['Группа']=frame['Группа'].fillna('Не учтено')
                st.dataframe(frame,hide_index=True,width='stretch',key='ordered_amount_details')
