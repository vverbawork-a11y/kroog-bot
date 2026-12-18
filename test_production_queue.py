"""Regression for paid priority orders across the admin journal pages."""
import asyncio
import json
import os
import tempfile
from contextlib import closing
from unittest.mock import patch

from aiohttp import web
import database
import shop


class Request:
    query = {}


async def check():
    database.init_db()
    shop.setup()
    with closing(database.get_connection()) as db,db:
        for i in range(1,16):
            details = dict(color="Белый",contact="private",rush=i in (2,4,7,8,11),rpm=45,
                           audio_link="secret",files={"label_a":{}},durations=["4:10","3:15"])
            db.execute("""INSERT INTO shop_orders
              (id,user_id,request_id,color_id,quantity,details,paid_at,cancelled,completed_at)
              VALUES(?,42,?,1,2,?,?,?,?)""",
              (i,str(i),json.dumps(details),None if i==7 else 90 if i==4 else 100,i==8,150 if i==9 else None))
        db.execute("INSERT INTO hidden_orders VALUES(10,110)")
        for i,stage in [(3,"production"),(5,"sent"),(6,"ready"),(11,"production"),(12,"paid")]:
            db.execute("INSERT INTO order_progress VALUES(?,?,101,1,0)",(i,stage))
    with patch.object(shop,"is_manager",return_value=False):
        try:
            await shop.manager_orders(Request())
        except web.HTTPForbidden:
            pass
        else:
            raise AssertionError("Manager access required")
    with patch.object(shop,"is_manager",return_value=True):
        page=json.loads((await shop.manager_orders(Request())).body)
        assert len(page["orders"])==5
        queue=page["production_queue"]
        assert [x["id"] for x in queue]==[11,3,4,2,1,12,13,14,15]
        assert queue[2]["stage"]=="paid" and queue[2]["rush"]
        assert "private" not in str(queue) and "secret" not in str(queue)
        with closing(database.get_connection()) as db,db:
            db.execute("INSERT INTO order_progress VALUES(4,'production',105,1,0)")
            db.execute("INSERT INTO order_progress VALUES(3,'sent',106,1,0)")
        queue=json.loads((await shop.manager_orders(Request())).body)["production_queue"]
        assert [x["id"] for x in queue if x["stage"]=="paid"][0]==2
        assert all(x["id"]!=3 for x in queue)


def test_production_queue():
    with tempfile.TemporaryDirectory() as tmp, patch.object(database,"DB_PATH",os.path.join(tmp,"queue.db")):
        asyncio.run(check())


if __name__=="__main__":
    test_production_queue()
    print("Queue OK")
