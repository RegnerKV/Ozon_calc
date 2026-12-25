from ozon_profit.core import connect,get_setting
from ozon_profit.result_grid import saved_state,save_state,PREFIX


def test_pins_unpin_width_and_separate_modes_survive_database_restart(tmp_path):
    path=tmp_path/'profit.db';db=connect(path);columns=['Артикул','Заказано, шт.','Прибыль']
    save_state(db,'products',[dict(colId='Прибыль',pinned='left',width=210),dict(colId='Артикул',pinned=None,width=230)],columns)
    save_state(db,'categories',[dict(colId='Категория',pinned='left',width=250)],['Категория'])
    db.close();db=connect(path)
    assert saved_state(db,'products',columns)[0]==dict(colId='Прибыль',pinned='left',width=210)
    assert saved_state(db,'categories',['Категория'])[0]['pinned']=='left'
    save_state(db,'products',[dict(colId='Прибыль',pinned=None,width=210)],columns)
    assert saved_state(db,'products',columns)[0]['pinned'] is None
    assert saved_state(db,'categories',['Категория'])[0]['pinned']=='left'


def test_bad_old_and_unknown_column_state_does_not_change_financial_data():
    db=connect(':memory:');db.execute('INSERT INTO products VALUES(?,?)',('demo','Demo'));db.commit()
    save_state(db,'products',[dict(colId='unknown',pinned='left'),dict(colId='Profit',pinned='invalid',width=float('nan'),amount=99)],['Profit'])
    assert saved_state(db,'products',['Profit'])==[dict(colId='Profit',pinned=None)]
    before=get_setting(db,PREFIX+'products')
    for bad in (None,{},[None]):save_state(db,'products',bad,['Profit'])
    assert get_setting(db,PREFIX+'products')==before
    assert db.execute('SELECT count(*) FROM operations').fetchone()[0]==0
    assert db.execute('SELECT count(*) FROM costs').fetchone()[0]==0
