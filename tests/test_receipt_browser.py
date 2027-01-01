"""Offline tests for the desktop sale guard and the exact package served to users."""
import datetime as dt
import importlib.util
from pathlib import Path
import time
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1]/"miniapp"
SRC=ROOT/"receipts"
spec=importlib.util.spec_from_file_location("receipt_agent", SRC/"agent.py")
agent=importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)


class ReceiptBrowser(unittest.TestCase):
    def test_browser_archive(self):
        with zipfile.ZipFile(ROOT/"assets"/"KROOG-Receipts-129.zip") as z:
            names={"Install-VPS.sh","README.txt","Start.command","VPS.command","agent.py",
                   "desktop.sh","kroog-checks.service","view.sh"}
            self.assertEqual(set(z.namelist()),{"KROOG-Receipts/"+n for n in names})
            for name in z.namelist():
                self.assertEqual(z.read(name),(SRC/Path(name).name).read_bytes())
                if name.endswith((".sh",".command")):
                    self.assertTrue((z.getinfo(name).external_attr>>16)&0o100)

    def test_guard(self):
        seller="123456789012"
        line=dict(name="Изготовление виниловых пластинок по индивидуальному заказу K-AAAB",
                  quantity=1,amount="1123.45")
        shipping=dict(name="Доставка СДЭК",quantity=1,amount="91.00")
        sale=dict(seller=seller,job="a"*32,paid=int(time.time()),items=[line,shipping],total="1214.45")
        form=dict(totalAmount=1214.45,services=[line,shipping],client=dict(incomeType="FROM_INDIVIDUAL"),
                  operationTime=dt.datetime.fromtimestamp(sale["paid"],agent.MSK).isoformat())
        self.assertTrue(agent.correct(form,sale,seller))
        self.assertFalse(agent.correct(form,sale,"000000000000"))
        self.assertFalse(agent.correct(form,sale|dict(paid=sale["paid"]-3600),seller))
        for error in [dict(services=[line]),dict(client=dict(incomeType="FROM_LEGAL_ENTITY")),
                      dict(totalAmount="1214.46"),dict(totalAmount=float("nan")),
                      dict(services=[line|dict(name="Иная позиция"),shipping]),
                      dict(services=[line|dict(quantity=2),shipping]),
                      dict(ignoreMaxTotalIncomeRestriction=True),dict(operationTime="2001-01-01T12:00:00Z")]:
            self.assertFalse(agent.correct(form|error,sale,seller))
