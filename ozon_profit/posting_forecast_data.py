"""Allowlisted, non-personal posting prices and route fields."""
from decimal import Decimal


def _scalar(value):
    if isinstance(value,Decimal):return str(value) if value.is_finite() else None
    return value if isinstance(value,(str,int,float)) and not isinstance(value,bool) else None


def _price(value):
    if isinstance(value,dict):return {key:_scalar(value.get(key)) for key in ('amount','currency')}
    return _scalar(value)


def details(item,kind):
    finance=item.get('financial_data') or {};analytics=item.get('analytics_data') or {}
    if not isinstance(finance,dict):finance={}
    if not isinstance(analytics,dict):analytics={}
    products=[]
    for p in finance.get('products') or []:
        if not isinstance(p,dict):continue
        clean={k:(_price(p[k]) if k in ('price','customer_price') else _scalar(p[k])) for k in ('product_id','quantity','price','customer_price','currency_code','customer_currency_code','commission_percent','commissions_currency_code') if k in p}
        c=p.get('commission')
        if isinstance(c,dict):
            if 'percent' in c:clean['commission_percent']=_scalar(c['percent'])
            if 'currency' in c:clean['commissions_currency_code']=_scalar(c['currency'])
        products.append(clean)
    return dict(version=1,cluster_from=_scalar(finance.get('cluster_from')),cluster_to=_scalar(finance.get('cluster_to')),
        warehouse_id=_scalar(analytics.get('warehouse_id')),products=products)
