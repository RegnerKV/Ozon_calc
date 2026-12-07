"""Shared editable UNIT fields and visible planning presets."""
import json
from pathlib import Path
from .unit_economics import reference

GROUPS=[
 ('Товар и цена',['B','C','D','E','F','I','M','N','P','Q','R','T','U','J','L']),
 ('Поставка FBO и кросс-докинг',['AB','AC','G','H','AJ','AF','AH']),
 ('Отгрузка и возвраты FBS',['AV','AW','AX','AZ','BA','BD','BE']),
 ('Переупаковка и утилизация',['BU','BX','CB','CC','CH']),
 ('Хранение',['CL','CN','CO']),
 ('Реклама, прочие расходы и выплаты',['CX','DB','DF','DJ','DK']),
 ('Налог и НДС — плановые предположения',['DU','DV','DW','DX','DY'])]
PERCENTS=set('I R T U J L AJ AZ BA BX CC CH CN CX DB DF DW DX DY'.split())
BOOLS={'AF','AH','AW'}
DEFAULTS=dict(R=1,T=None,U=None,I=0,G=None,H=None,AJ=1,AF=False,AH=False,AW=False,AZ=0,BA=0,
    BX=0,CB=25,CC=0,CH=0,CL='Обычные',CN=0,CO=0,CX=0,DB=.015,DF=0,DJ='Стандартный график',DK='Ozon Банк',DU='Доход',DV='Доход',DX=0,DY=0,BD='FBO')
OPTIONS=dict(AC=['Склады','Сортировочные центры','Пункты выдачи заказов (ПВЗ)','Пункты приёма заказов (ППЗ)','Отгрузка курьеру Ozon*'],
    AV=['0-6 часов','6,5–7 часов','7,5–8 часов','8,5–9 часов','9,5–10 часов','10,5–11 часов','11,5–12 часов','12,5–13 часов','13,5–14 часов','14,5–15 часов','15,5–16 часов','16,5–17 часов','17,5 часов и более'],
    AX=['0–2%','2,1–5%','5,1–10%','10,1–20%','Больше 20%'],BD=['FBO','FBS'],
    BE=['Самоприемка СЦ','СЦ','ППЗ и ПВЗ','ППЗ УТК Садовод, Люблино, Фуд Сити в Москве','ППЗ Горбушка'],
    BU=['Пакет','Коробка XS','Коробка S','Коробка M','Коробка L','Коробка XL'],CL=['Обычные','КГТ','Пожароопасные','Шины'],
    DJ=['Ежедневные выплаты','На следующей неделе','Через 1 неделю','Через 2 недели','Стандартный график'],DK=['Ozon Банк','Другой банк'],DU=['Доход','Доход - расход'],DV=['Доход','Доход - расход'])


def examples():return json.loads((Path(__file__).with_name('unit_data')/'examples.json').read_text(encoding='utf-8'))


def defaults():return {**DEFAULTS,'weights':dict(reference()['weights']),'fbo_clusters':[],'fbs_clusters':[],'closed':[]}


