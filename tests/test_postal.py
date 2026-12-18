import unittest
from unittest.mock import patch, MagicMock, AsyncMock
import test_miniapp
import website


class PostalTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_miniapp.MiniAppOrderTests.asyncSetUp
    asyncTearDown = test_miniapp.MiniAppOrderTests.asyncTearDown
    headers = test_miniapp.MiniAppOrderTests.headers
    route = "/api/postal/quote"
    params = dict(origin="101000", destination="190000", weight=300, length=34, width=34, height=3)

    async def test_access(self):
        self.assertTrue(website.MANAGER["POST"].fullmatch(self.route))
        self.assertFalse(website.PUBLIC["POST"].fullmatch(self.route))
        res = await self.client.post(self.route, headers=self.headers(43), json=self.params)
        self.assertEqual(res.status, 403)
        for override in [dict(origin="invalid"), dict(weight=True), dict(width=0), dict(height=200)]:
            res = await self.client.post(self.route, headers=self.headers(42), json=self.params | override)
            self.assertEqual(res.status, 400)

    async def test_volume_and_tax(self):
        postal = MagicMock()
        response = postal.return_value.__aenter__.return_value
        response.status = 200
        obj = {"from":101000, "to":190000, "id":4030, "weight":694, "pay":36721,
               "paynds":44800, "delivery":{"min":2,"max":2}}
        response.json = AsyncMock(return_value=obj)
        with patch("aiohttp.ClientSession.get",postal):
            res = await self.client.post(self.route, headers=self.headers(42), json=self.params)
            self.assertEqual(await res.json(),dict(kopecks=44800,volume=694,weight=694,days=[2,2]))
            self.assertIn("weight=694",postal.call_args.args[0])
            obj["errors"]=[{"code":1200}]
            res = await self.client.post(self.route, headers=self.headers(42), json=self.params)
            self.assertEqual(res.status,502)
