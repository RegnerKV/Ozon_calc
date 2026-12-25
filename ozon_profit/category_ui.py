"""Selected-category detail cards share the same sums as the result table."""
import streamlit as st
from .core import ZERO
from .category_metrics import counts
from .result_views import category_romi
from .presentation import cash,units
from .kpi import metric,tone
from .romi import percent,NOTE
from .limit_price_drr import ratio
from .product_metrics import profit_per_sold,PER_SOLD_NOTE


def panel(groups,members,ordered,prior_groups,prior_known,product_ads_known,limit_base,perf,advertising,romi_allowed,marketplace_help):
    selected=st.selectbox('Посмотреть категорию',list(members),key='category_dashboard')
    p=groups.get(selected);c=counts(ordered,members[selected])
    st.caption('Категория — часть артикула до первого «_». Общие расходы уже распределены по товарам и здесь суммируются один раз.')
    cols=st.columns(4)
    for col,key,label,value in zip(cols,('ordered','sold','cancelled','returned'),
            ('Заказано по категории','Продано по категории','Отменено по категории','Возвраты по категории'),
            (c['total'],p['sold_quantity'] if p else None,c['cancelled'],p['returned_quantity'] if p else None)):
        metric(col,'category_'+key,label,units(value) if value is not None else 'Нет данных')
    unit_col,note_col=st.columns([1,2]);per_sold=profit_per_sold(p)
    metric(unit_col,'category_sold_unit_profit','Чистая прибыль за проданную единицу',cash(per_sold) if per_sold is not None else 'Нет данных',tone('profit',per_sold),help=PER_SOLD_NOTE)
    note_col.caption(PER_SOLD_NOTE)
    if p is None:
        st.info('По этой категории есть заказы, но нет финансовых данных за выбранный период.')
        return
    st.caption('Артикулов в категории: '+str(len(members[selected])))
    base=sum((limit_base['products'].get(a,ZERO) for a in members[selected]),ZERO) if limit_base['total'] is not None else None
    expense=(sum((perf['products'].get(a,ZERO) for a in members[selected]),ZERO) if perf and perf['unassigned']==0 else
             p['advertising'] if product_ads_known and not perf and advertising['unassigned']==0 else None)
    limit_drr=ratio(expense,base)
    cols=st.columns(3)
    metric(cols[0],'category_drr','ДРР категории от реализации',percent(p['drr']) if product_ads_known else 'Нет данных рекламы',tone('drr',p['drr'] if product_ads_known else None))
    metric(cols[1],'category_limit_drr','ДРР категории относительно предельной цены',percent(limit_drr),tone('drr',limit_drr))
    metric(cols[2],'category_romi','ROMI категории',percent(category_romi(p,romi_allowed)),help=NOTE)
    previous=prior_groups.get(selected)
    prior_revenue=previous['revenue'] if previous else ZERO if prior_known else None
    cols=st.columns(4)
    metric(cols[0],'category_profit','Чистая прибыль по категории',cash(p['profit']) if not p['blocked'] else 'Недостаточно данных',tone('profit',p['profit'] if not p['blocked'] else None))
    metric(cols[1],'category_revenue','Реализация по категории',cash(p['revenue']),tone('revenue',p['revenue'],prior_revenue))
    metric(cols[2],'category_units','Итог по категории',units(p['quantity']))
    metric(cols[3],'category_marketplace','Расходы на Ozon по категории, %',percent(p['marketplace_percent']),help=marketplace_help)
    cols=st.columns(4)
    metric(cols[0],'category_costs','Себестоимость категории',cash(p['costs']))
    metric(cols[1],'category_tax','Налоги по категории',cash(p['tax']))
    metric(cols[2],'category_ads','Реклама по категории',cash(p['advertising']) if product_ads_known else 'Нет данных рекламы')
    metric(cols[3],'category_margin','Процент прибыли категории',percent(p['margin']),tone('margin',p['margin']))
    st.caption('Проценты рассчитаны от сумм категории.')
