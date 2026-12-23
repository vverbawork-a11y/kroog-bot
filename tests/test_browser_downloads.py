"""Test signed issuance and short-lived, file-scoped Telegram downloads."""
import asyncio
import errno
import json
import shutil
from pathlib import Path
import unittest
from unittest.mock import patch

from aiohttp import web

import browser_downloads
import test_miniapp

CHROME = shutil.which("google-chrome")


class BrowserDownloads(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        create = test_miniapp.shop.application

        def with_fixture():
            app = create()

            async def start(request):
                return web.Response(text="""<!doctype html>
                    <a id="save" download="KROOG_LABELS_A4_Graphtec.pdf">Скачать</a>
                    <script>
                    const link=document.getElementById("save");
                    link.href="/download/"+location.hash.slice(1)+"/"+link.download;
                    link.click();
                    </script>""", content_type="text/html")

            app.router.add_get("/test-click", start)
            return app

        with patch.object(test_miniapp.shop, "application", with_fixture):
            await test_miniapp.MiniAppOrderTests.asyncSetUp(self)

    asyncTearDown = test_miniapp.MiniAppOrderTests.asyncTearDown
    headers = test_miniapp.MiniAppOrderTests.headers
    params = test_miniapp.MiniAppOrderTests.params
    submit = test_miniapp.MiniAppOrderTests.submit

    async def issue(self, order=0, field="label_a", uid=42):
        return await self.client.post("/api/order-download", json={"id": order, "field": field},
                                      headers=self.headers(uid))

    async def redeem(self, key):
        return await self.client.post("/download", data={"key": key})

    async def export(self, part, offset=0, key="", final=False, kind="labels", uid=42):
        return await self.client.post("/api/print-export", data=part, headers={
            **self.headers(uid), "X-Print-Kind": kind, "X-Print-Key": key, "X-Print-Offset": str(offset),
            "X-Print-Final": "1" if final else "0"})

    async def test_only_manager_can_issue_valid_order_fields(self):
        self.assertEqual((await self.client.post("/api/order-download")).status, 401)
        self.assertEqual((await self.issue(uid=43)).status, 403)
        self.assertEqual((await self.issue(field="../sample")).status, 400)
        self.assertEqual((await self.issue(order=-1)).status, 400)
        self.assertEqual((await self.redeem("invalid")).status, 410)
        self.assertEqual((await self.redeem("x"*300)).status, 413)

    async def test_proof_and_real_order_file_redeem_once(self):
        order = (await (await self.submit(self.params())).json())["id"]
        for oid, field in [(0, "label_a"), (order, "sleeve_front")]:
            source = await self.client.get(f"/api/orders/{oid}/artwork/{field}", headers=self.headers(42))
            key = (await (await self.issue(oid, field)).json())["key"]
            self.assertRegex(key, r"^[A-Za-z0-9_-]{43}$")
            page = await self.client.get("/download")
            self.assertIn("history.replaceState", await page.text())
            saved = await self.redeem(key)
            self.assertEqual(saved.status, 200)
            self.assertTrue(saved.headers["Content-Disposition"].startswith("attachment"))
            self.assertIn("no-store", saved.headers["Cache-Control"])
            self.assertEqual(await saved.read(), await source.read())
            self.assertEqual((await self.redeem(key)).status, 410)

    async def test_pdf_in_parts_immutable_once_complete(self):
        for kind, name in [("labels", "LABELS_A4"), ("graphtec", "LABELS_A4_Graphtec"),
                           ("sleeve", "SLEEVE_594x650")]:
            first = b"%PDF-1.6\n" + b"A" * 390000
            last = b"XYZ\n%%EOF\n"
            key = (await (await self.export(first, kind=kind)).json())["key"]
            self.assertEqual((await self.redeem(key)).status, 410)
            self.assertEqual((await self.export(last, 1, key, True, kind)).status, 409)
            ready = await self.export(last, len(first), key, True, kind)
            self.assertEqual((await ready.json())["offset"], len(first+last))
            self.assertEqual((await self.export(last, len(first+last), key, True, kind)).status, 409)
            saved = await self.redeem(key)
            self.assertEqual(saved.content_type, "application/pdf")
            self.assertIn(name + ".pdf", saved.headers["Content-Disposition"])
            self.assertEqual(await saved.read(), first+last)
            self.assertEqual((await self.redeem(key)).status, 410)

    async def test_reject_corrupt_oversize_and_expired_files(self):
        pdf = b"%PDF-1.6\n1\n%%EOF\n"
        self.assertEqual((await self.export(pdf, uid=43)).status, 403)
        self.assertEqual((await self.export(b"html", final=True)).status, 400)
        self.assertEqual((await self.export(b"%PDF-1.6", final=True)).status, 400)
        self.assertEqual((await self.export(pdf + b"x"*800000)).status, 413)
        with patch.object(browser_downloads, "MAX_PDF", 8):
            self.assertEqual((await self.export(pdf, final=True)).status, 413)
        with patch.object(browser_downloads, "TTL", .01):
            key = (await (await self.export(pdf, final=True)).json())["key"]
            await asyncio.sleep(.03)
            self.assertEqual((await self.redeem(key)).status, 410)

    async def test_native_get_returns_only_the_named_file_and_supports_head(self):
        created = (await (await self.submit(self.params())).json())["id"]
        for oid, field in [(0, "label_a"), (created, "sleeve_front")]:
            ticket = await (await self.issue(oid, field)).json()
            path = f'/download/{ticket["key"]}/{ticket["name"]}'
            self.assertEqual(ticket["name"], f"KROOG_{field}.jpg")
            self.assertEqual((await self.client.get(path + ".pdf")).status, 410)
            check = await self.client.head(path)
            self.assertEqual(check.status, 200)
            self.assertEqual(await check.read(), b"")
            self.assertEqual(check.headers["Access-Control-Allow-Origin"], "https://web.telegram.org")
            self.assertEqual(check.headers["Content-Disposition"], f'attachment; filename="{ticket["name"]}"')
            source = await self.client.get(f"/api/orders/{oid}/artwork/{field}", headers=self.headers(42))
            expected = await source.read()
            for _ in range(3):
                saved = await self.client.get(path)
                self.assertEqual(saved.status, 200)
                self.assertEqual(await saved.read(), expected)
            self.assertEqual((await self.client.get(path)).status, 410)

    async def test_native_pdf_probes_and_range(self):
        pdf = b"%PDF-1.6\n" + b"a"*370000 + b"\n%%EOF\n"
        key = (await (await self.export(pdf, final=True, kind="graphtec")).json())["key"]
        path = f"/download/{key}/KROOG_LABELS_A4_Graphtec.pdf"
        self.assertEqual((await self.client.options(path)).status, 204)
        check = await self.client.head(path)
        self.assertEqual(check.status, 200)
        self.assertEqual(check.content_length, len(pdf))
        self.assertEqual(check.content_type, "application/pdf")
        self.assertEqual(check.headers["Access-Control-Allow-Origin"], "https://web.telegram.org")
        slices = [await self.client.get(path, headers={"Range":value}) for value in ("bytes=0-6", "bytes=-6")]
        self.assertEqual([r.status for r in slices], [206,206])
        self.assertEqual([await r.read() for r in slices], [pdf[:7], pdf[-6:]])
        self.assertEqual((await self.client.get(path, headers={"Range":"bytes=800000-"})).status, 416)
        saved = await self.client.get(path, headers={"Origin":"https://web.telegram.org"})
        self.assertEqual(saved.status, 200)
        self.assertEqual(saved.headers["Content-Disposition"], 'attachment; filename="KROOG_LABELS_A4_Graphtec.pdf"')
        self.assertIn("no-store", saved.headers["Cache-Control"])
        self.assertEqual(await saved.read(), pdf)

    @unittest.skipUnless(CHROME, "headless Chrome required")
    async def test_attachment_saves_pdf_to_disk(self):
        pdf = b"%PDF-1.6\n" + b"A"*5000 + b"\n%%EOF\n"
        key = (await (await self.export(pdf, final=True, kind="graphtec")).json())["key"]
        root = Path(self.tmp.name)
        profile = root / "chrome"
        (profile / "Default").mkdir(parents=True)
        (profile / "Default" / "Preferences").write_text(json.dumps({
            "download": {"default_directory": str(root), "prompt_for_download": False}}))
        url = str(self.client.make_url("/test-click")) + "#" + key
        proc = await asyncio.create_subprocess_exec(
            CHROME, "--headless", "--no-first-run", "--no-default-browser-check",
            "--disable-dev-shm-usage", "--disable-background-networking",
            "--user-data-dir=" + str(profile), url, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL)
        try:
            dst = root / "KROOG_LABELS_A4_Graphtec.pdf"
            for _ in range(300):
                if dst.exists() or proc.returncode is not None:
                    break
                await asyncio.sleep(.1)
            self.assertTrue(dst.exists(), f"No file downloaded in browser tab, exit {proc.returncode}, {list(root.iterdir())}")
            self.assertEqual(dst.read_bytes(), pdf)
        finally:
            if proc.returncode is None:
                proc.terminate()
            await asyncio.wait_for(proc.wait(), 10)
            # Chromium helper processes may finish writing profile files after
            # the parent exits. Drain this profile before the fixture removes root.
            for attempt in range(10):
                try:
                    shutil.rmtree(profile)
                    break
                except FileNotFoundError:
                    if not profile.exists():
                        break
                except OSError as error:
                    if error.errno != errno.ENOTEMPTY or attempt == 9:
                        raise
                await asyncio.sleep(.1)
