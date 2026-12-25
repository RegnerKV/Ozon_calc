"""Categories aggregate already allocated article results, never allocate again."""
from collections import defaultdict
from .core import ZERO
from .product_metrics import FIELDS
from .ordered_units import product_counts


def category(article):
    return str(article).strip().split('_',1)[0].casefold() or 'Без категории'


def grouped(products):
    groups={}
    for article,p in products.items():
        name=category(article)
        if name not in groups:
            groups[name]=dict(**{k:ZERO for k in FIELDS},quantity=ZERO,sold_quantity=ZERO,returned_quantity=ZERO,
                          blocked=False,estimated=False,approximate=False,members=[],marketplace_known=True,drr_known=True)
        group=groups[name];group['members'].append(article)
        for field in (*FIELDS,'quantity','sold_quantity','returned_quantity'):group[field]+=p[field]
        for field in ('blocked','estimated','approximate'):group[field]|=p[field]
        group['marketplace_known']&=p['marketplace_known']
        group['drr_known']&=p['drr_known']
    for g in groups.values():
        g['marketplace_percent']=g['marketplace_costs']/g['revenue']*100 if g['marketplace_known'] and g['revenue']>0 else None
        g['drr']=g['advertising']/g['revenue']*100 if g['drr_known'] and g['revenue']>0 else None
        g['margin']=g['profit']/g['revenue']*100 if not g['blocked'] and g['revenue']>0 else None
        g['unit_profit']=g['profit']/g['quantity'] if not g['blocked'] and g['quantity']>0 else None
    return groups


def members(products,ordered):
    groups=defaultdict(list)
    for article in sorted(set(products)|set(ordered['products'])):groups[category(article)].append(article)
    return dict(sorted(groups.items()))


def counts(ordered,articles):
    values=[product_counts(ordered,a) for a in articles]
    return {field:sum(v[field] for v in values) if all(v[field] is not None for v in values) else None for field in ('total','cancelled')}
