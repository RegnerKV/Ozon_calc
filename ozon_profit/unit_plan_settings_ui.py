"""Visible planning assumptions, stored independently of actual finance settings."""
from copy import deepcopy
from datetime import date
import json
import pandas as pd
import streamlit as st
from . import unit_plan as model,unit_plan_tariffs as tariff,unit_store as store
from .core import get_setting,set_setting

TAX={'none':'Без налога','usn_d':'УСН Доходы','usn_dr':'УСН Доходы − расходы','osno':'ОСНО (ООО)'}
POINTS={'sc':'СЦ — самоприёмка','sc_trust':'СЦ — доверительная / поштучная','courier':'Курьер','pvz':'ПВЗ / ППЗ','utk':'ППЗ УТК','gorb':'ППЗ Горбушка'}

def defaults(db):
    base=model.defaults(store.today())
    saved=get_setting(db,'unit_plan_defaults','')
    if saved:
        try:base.update(json.loads(saved))
        except (ValueError,TypeError):pass
    return base


def settings(db,initial,key):
    cfg=deepcopy(initial)
    def k(name):return key+name
    with st.expander('Условия планового расчёта',expanded=True):
        st.caption('Это плановые предположения. Настройки фактического финансового учёта и история начислений не меняются.')
        a,b,c=st.columns(3)
        cfg['as_of']=str(a.date_input('Тарифы на дату',date.fromisoformat(cfg['as_of']),key=k('date'),format='DD.MM.YYYY'))
        cfg['acquiring_pct']=b.number_input('Эквайринг, %',0.,100.,float(cfg['acquiring_pct']),key=k('acq'))
        cfg['lastmile_pct']=c.number_input('Доставка до места выдачи, %',0.,100.,float(cfg['lastmile_pct']),key=k('lastmile'))
        names=list(TAX);cfg['tax_system']=a.selectbox('Налоговая система плана',names,index=names.index(cfg['tax_system']),format_func=TAX.get,key=k('taxsys'))
        cfg['tax_rate']=b.number_input('Ставка налога плана, %',0.,100.,float(cfg['tax_rate']),key=k('taxrate'),disabled=cfg['tax_system']=='none')
        cfg['legal']=c.selectbox('Форма бизнеса',['ip','ooo'],index=0 if cfg['legal']=='ip' else 1,format_func=lambda x:'ИП' if x=='ip' else 'ООО',key=k('legal'))
        cfg['has_staff']=a.checkbox('Есть сотрудники',bool(cfg['has_staff']),key=k('staff'))
        cfg['ip_variable_pct']=b.number_input('Переменные взносы ИП, %',0.,100.,float(cfg['ip_variable_pct']),key=k('ipvariable'),disabled=cfg['legal']!='ip')
        if cfg['legal']=='ip':st.caption('Переменные взносы — плановая оценка по указанному проценту, без годового порога 300 000 ₽. Фиксированные взносы задаются в параметрах товара.')
        days=[0,14,28,42,56,84,112,168]
        cfg['deferral_days']=c.selectbox('Отсрочка выплат, дней',days,index=days.index(cfg['deferral_days']),key=k('deferral'))
        choices=['old','new'] if cfg['as_of']>='2026-12-01' else ['old']
        cfg['coinvest_mode']=a.selectbox('Зачёт соинвеста',choices,index=choices.index(cfg['coinvest_mode']) if cfg['coinvest_mode'] in choices else 0,format_func=lambda x:'С 01.12.2026 — предварительная модель' if x=='new' else 'Баллы и премия — прежний порядок',key=k('coinvest'))
        cfg['fashion_program']=b.checkbox('Кабинет участвует в Fashion 27%',bool(cfg['fashion_program']),key=k('fashion'))
        cfg['no_other_expenses']=st.checkbox('Других расходов, кроме заполненных, нет',bool(cfg['no_other_expenses']),key=k('noextras'))
        st.caption('Эта отметка задаёт ноль только для незаполненных дополнительных расходов плана. Комиссия, выкуп, реклама, себестоимость и необходимые тарифы всё равно должны быть известны. Данные факта она не заменяет.')
        save_defaults=st.button('Сохранить условия для новых планов',key=k('defaults'))
    with st.expander('Логистика и поставки'):
        mode=['clusters','manual'];cfg['logistics_mode']=st.radio('Расчёт логистики',mode,index=mode.index(cfg['logistics_mode']),format_func=lambda x:'По кластерам и тарифам' if x=='clusters' else 'Ввести ставки за заказ вручную',key=k('logmode'),horizontal=True)
        if cfg['logistics_mode']=='manual':
            if cfg.get('rate_source'):
                st.caption('Плановые ставки восстановлены из: '+str(cfg['rate_source'])+'. При смене ценового диапазона, объёма или поставки потребуются новые ставки.')
                if st.button('Ввести новые ставки вместо восстановленных',key=k('replace_rates')):st.session_state[k('rates_unlocked')]=True
                if st.session_state.get(k('rates_unlocked')):
                    for field in ('manual_volume_tier','manual_volume','manual_price_band','manual_scheme','manual_supply_mode','manual_supply_channel','manual_supply_zone','manual_pallet_liters'):cfg.pop(field,None)
                    cfg.pop('rate_source',None)
            a,b,c=st.columns(3)
            for col,name,label in [(a,'forward_tariff','Прямая логистика за заказ, ₽'),(b,'reverse_tariff','Обратная логистика за невыкуп, ₽'),(c,'crossdock_unit','Кросс-докинг на штуку, ₽')]:
                if k(name) not in st.session_state:st.session_state[k(name)]=float(cfg[name]) if cfg.get(name) is not None else None
                cfg[name]=col.number_input(label,min_value=0.,value=None,key=k(name))
        else:
            cfg['warehouses']=st.multiselect('Кластеры размещения FBO',tariff.origins(),default=cfg.get('warehouses',[]),key=k('warehouses'))
            demand=pd.DataFrame([{'Кластер доставки':c,'Доля заказов, %':float(cfg.get('shares',{}).get(c,0))} for c in tariff.clusters()])
            edited=st.data_editor(demand,hide_index=True,width='stretch',disabled=['Кластер доставки'],column_config={'Доля заказов, %':st.column_config.NumberColumn(min_value=0.,max_value=100.)},key=k('shares'))
            cfg['shares']={r['Кластер доставки']:float(r['Доля заказов, %']) for r in edited.to_dict('records') if r['Доля заказов, %']}
            st.caption('Сумма долей: '+str(round(sum(cfg['shares'].values()),3))+'%. Нулевые доли означают, что в сценарии нет заказов в этот кластер.')
        a,b,c=st.columns(3)
        modes=['box','pallet','self'];cfg['supply_mode']=a.selectbox('Поставка FBO',modes,index=modes.index(cfg['supply_mode']),format_func=lambda x:{'box':'Кросс-докинг — коробки','pallet':'Кросс-докинг — паллеты','self':'Сами / транспортная компания'}[x],key=k('supplymode'))
        channels=['sc','pvz','ppz'];cfg['supply_channel']=b.selectbox('Точка сдачи кросс-докинга',channels,index=channels.index(cfg['supply_channel']),format_func=lambda x:{'sc':'СЦ','pvz':'ПВЗ','ppz':'ППЗ'}[x],key=k('channel'))
        zones=list(tariff.reference()['TRF']['XD']);cfg['supply_zone']=c.selectbox('Тарифная зона сдачи',zones,index=zones.index(cfg['supply_zone']) if cfg.get('supply_zone') in zones else None,key=k('zone'))
        cfg['fbs_origin']=a.selectbox('Кластер отгрузки FBS',tariff.origins(),index=tariff.origins().index(cfg['fbs_origin']) if cfg.get('fbs_origin') in tariff.origins() else None,key=k('fbsorigin'))
        points=list(POINTS);cfg['fbs_point']=b.selectbox('Точка сдачи FBS',points,index=points.index(cfg['fbs_point']) if cfg.get('fbs_point') in points else None,format_func=POINTS.get,key=k('fbspoint'))
        cfg['returns_to_ozon']=c.checkbox('Возврат FBS на склад Ozon',bool(cfg.get('returns_to_ozon',True)),key=k('returns'))
        if cfg['as_of']>='2026-11-19':
            hours=[str(i) for i in range(6,19)];cfg['fbs_hours']=a.selectbox('Время отгрузки FBS, часов',hours,index=hours.index(str(cfg['fbs_hours'])),format_func=lambda x:'До 6 включительно' if x=='6' else '17,5 и больше' if x=='18' else x,key=k('hours'))
            indices=['2','5','10','20','99'];cfg['fbs_index']=b.selectbox('Индекс ошибок FBS',indices,index=indices.index(str(cfg['fbs_index'])),format_func=lambda x:{'2':'0–2%','5':'2,1–5%','10':'5,1–10%','20':'10,1–20%','99':'Больше 20%'}[x],key=k('index'))
            cfg['fbs_late_pct']=c.number_input('Доля опозданий FBS, %',0.,100.,float(cfg['fbs_late_pct']),key=k('late'))
        else:cfg['old_speed_pct']=a.number_input('Скидка за скорость FBS, п.п.',-2.,3.,float(cfg['old_speed_pct']),key=k('oldspeed'))
        st.caption('Снимок тарифов — 07.12.2026. Смена даты выбирает тарифные правила; сохранённые планы не переключаются по сегодняшней дате. Собственную доставку и хранение задавайте отдельными расходами.')
    if save_defaults:
        try:model.validate_settings(cfg);set_setting(db,'unit_plan_defaults',json.dumps(cfg,ensure_ascii=False));st.success('Условия для новых планов сохранены.')
        except ValueError as exc:st.error(str(exc))
    return cfg
