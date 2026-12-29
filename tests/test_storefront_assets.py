"""Regression tests for the KROOG mobile catalogue and original artwork."""
import re
import unittest
from pathlib import Path

import colours


ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "miniapp" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "miniapp" / "assets" / "shop.js").read_text(encoding="utf-8")
CSS = (ROOT / "miniapp" / "assets" / "shop.css").read_text(encoding="utf-8")
ASSETS = ROOT / "miniapp" / "assets"


class KROOGStorefrontTests(unittest.TestCase):
    def test_onest_font_and_license(self):
        brand = (ASSETS / "brand.css").read_text(encoding="utf-8")
        self.assertEqual(brand, (ROOT / "miniapp" / "brand.css").read_text(encoding="utf-8"))
        self.assertIn('--kroog-font: "Onest"', brand)
        self.assertIn('/assets/onest.woff2', brand)
        self.assertIn('font-weight:100 900', brand)
        self.assertTrue((ASSETS / "onest.woff2").read_bytes().startswith(b"wOF2"))
        self.assertIn("SIL Open Font License", (ASSETS / "Onest-OFL.txt").read_text())
        self.assertEqual([p.name for p in ASSETS.glob("*.woff2")], ["onest.woff2"])

    def test_all_supplier_photos_are_original_jpeg_files(self):
        photos = sorted((ASSETS / "supplier").glob("*.jpg"))
        self.assertEqual([p.name for p in photos],
                         [f"{i:02}.jpg" for i in range(32)])
        for photo in photos:
            with self.subTest(photo=photo.name):
                data = photo.read_bytes()
                self.assertGreaterEqual(len(data), 35000)
                self.assertTrue(data.startswith(bytes.fromhex("ffd8ff")))
                self.assertTrue(data.endswith(bytes.fromhex("ffd9")))
        self.assertEqual(
            sorted(idx for _, _, idx in colours.COLOURS), list(range(32)
        ))

    def test_order_form_replaces_colour_gallery_without_scrolling_below_stock(self):
        self.assertLess(HTML.index('id="colors"'), HTML.index('id="form"'))
        self.assertNotIn('id="incomingSection"', HTML)
        self.assertNotIn('id="unavailableSection"', HTML)
        self.assertIn('id="audioSetup"', HTML)
        self.assertIn('id="rpmTime"', HTML)
        self.assertNotIn('id="tracksA"', HTML)
        self.assertNotIn('id="tracksB"', HTML)
        self.assertNotIn('id="audioLink"', HTML)
        self.assertIn('Оформить заказ', HTML)
        self.assertIn('До 16 минут на сторону', HTML)
        self.assertIn('<b>33⅓ RPM</b> для альбомов.', HTML)
        self.assertIn('До 11 минут на сторону', HTML)
        self.assertIn('<b>45 RPM</b> для синглов.', HTML)
        self.assertNotIn("загруженности производства", HTML)
        self.assertNotIn("commentHelp", HTML)
        self.assertIn('id="addColor">Добавить другой цвет', HTML)
        self.assertLess(HTML.index('id="addColor"'), HTML.index('id="toDelivery"'))
        for style in (CSS, (ASSETS/"studio/index.html").read_text()):
            self.assertNotIn("guideGlow", style)
            self.assertIn("text-underline-offset:4px", style)
        self.assertIn('<h1 class="rule" id="colorHeading"><span>Заказ</span><span>12″</span></h1>', HTML)
        self.assertNotIn('sideTimes', HTML + JS)
        self.assertIn('/assets/review-star.svg', JS)
        self.assertNotIn('Чуть лучше качество', HTML)
        self.assertIn('id="rpmFaqLink"', HTML)
        self.assertIn('faqSpeed', JS)
        self.assertIn('Изготовление — от 3 рабочих дней', HTML)
        self.assertIn('Точную дату уточним при подтверждении заказа', HTML)
        self.assertIn('class="inline-logo"', HTML)
        self.assertIn('Мы в сети', HTML)
        self.assertLess(HTML.index('Мы в сети'), HTML.index('class="legal-info"'))
        self.assertIn('id="legalDialog"', HTML)
        self.assertNotIn('id="legalTitle"', HTML)
        self.assertIn('id="orderConsentError"', HTML)
        self.assertIn('id="deliveryConsentError"', HTML)
        self.assertIn('id="deliveryReceipt"', HTML)
        self.assertIn('typography.js', HTML)
        self.assertIn('MutationObserver', (ASSETS / 'typography.js').read_text(encoding='utf-8'))
        self.assertIn('Подтвердите согласие, чтобы продолжить.', HTML)
        self.assertIn('consent-pulse', CSS)
        self.assertNotIn('#receipt #ordersBack{margin-top:', CSS)
        self.assertNotIn('#requestDelivery{margin-top:', CSS)
        self.assertIn('border-radius:50%;background:#fff', CSS)
        self.assertIn('Заказ оформлен.\\n\\nМенеджер', JS)
        self.assertIn('Подтвердить данные доставки', HTML)
        self.assertIn('display("deliveryReceipt")', JS)
        self.assertLess(HTML.index('id="markPaid"'), HTML.index('id="ordersBack"'))
        self.assertLess(HTML.index('id="markComplete"'), HTML.index('id="requestDelivery"'))
        self.assertLess(HTML.index('id="requestDelivery"'), HTML.index('id="ordersBack"'))
        self.assertLess(HTML.index('id="ordersBack"'), HTML.index('id="cancelOrder"'))
        self.assertIn('id="stockHint"', HTML)
        self.assertIn('for (const c of catalog.colors) $("colors").append', JS)
        self.assertIn('$("stockHint").hidden=!choosing', JS)
        self.assertIn('shopScroll[shopView()]=window.scrollY', JS)
        self.assertIn('window.scrollTo(0,shopScroll[view])', JS)
        self.assertEqual(HTML.count('class="orderDock"'), 2)
        self.assertIn('position:sticky;bottom:0', CSS)

    def test_quiet_checkout_controls(self):
        for key in ("orderSteps", "changeColor", "editKit", "editSpeed", "editOptions"):
            self.assertNotIn(key, HTML + CSS + JS)
        for asset in (HTML, CSS, JS, (ASSETS/"studio/index.html").read_text(), (ASSETS/"studio/studio.js").read_text()):
            self.assertNotIn("✓", asset)
        self.assertIn("← К конструктору", HTML)
        checkout = HTML.split('id="checkoutStep"', 1)[1].split("</form>", 1)[0].rsplit("</fieldset>", 1)[0]
        self.assertIn("Связаться с менеджером", checkout.rsplit("<button", 1)[1])
        self.assertIn("#form .counter input::-webkit-inner-spin-button", CSS)
        self.assertIn("appearance:textfield", CSS)

    def test_generated_previews_are_uniform_and_source_images_untouched(self):
        from tempfile import TemporaryDirectory
        from PIL import Image
        from vinyl_previews import generate, BG
        with TemporaryDirectory() as folder:
            output = Path(folder)
            self.assertEqual(generate(ASSETS / "supplier", output), 32)
            self.assertEqual(generate(ASSETS / "supplier", output), 32)
            for i in range(32):
                path = output / f"{i:02}.jpg"
                self.assertTrue(path.exists(), path.name)
                with Image.open(path) as image:
                    self.assertEqual(image.size, (960, 960))
                    for point in ((0,0),(959,0),(0,959),(959,959)):
                        value = image.getpixel(point)
                        self.assertTrue(all(abs(value[j]-BG[j]) <= 5
                                            for j in range(3)),(path.name,value))
        self.assertIn('/assets/previews/', JS)
        self.assertIn('/assets/supplier/', JS)  # fallback/originals untouched
        self.assertNotIn('media.style.backgroundImage', JS)
        self.assertNotIn('data-atlas="29"', CSS)
        self.assertIn('background-image:none!important', CSS)
        self.assertIn('transform:none!important', CSS)
        self.assertIn('Заказ вне очереди', HTML)

    def test_renamed_and_hidden_colours(self):
        self.assertIn(("Розовый марбл", 6000, 18), colours.COLOURS)
        self.assertNotIn(("Лиловый марбл", 6000, 18), colours.COLOURS)

    def test_preorder_and_custom_print_labels(self):
        self.assertNotIn('"Нет в наличии"', JS)
        self.assertEqual(JS.count('c.incoming ? "Скоро в наличии" : "Под заказ"'), 2)
        self.assertIn('status.className="stock-overlay"', JS)
        self.assertIn('.stock-overlay{', CSS)
        self.assertIn('.tile-unavailable .tile-media::after', CSS)
        self.assertIn('.tile-incoming .tile-media::after', CSS)
        self.assertIn("Цветная печать конверта с вашим дизайном", HTML)
        self.assertIn("Цветная печать яблока с вашим дизайном", HTML)
        self.assertIn("Яблоком называют центральную этикетку пластинки.", HTML)

    def test_catalog_price_has_its_own_line(self):
        self.assertIn('priceLine.className="caption-price"', JS)
        self.assertIn('priceLine.textContent="от "+money(c.price)', JS)
        self.assertIn('info.append(priceLine)', JS)
        self.assertIn('.caption-price{display:block}', CSS)
        self.assertNotIn('шт. · от ', JS)

    def test_speed_faq_starts_with_duration(self):
        answer = HTML.split('id="faqSpeed">', 1)[1].split('</article>', 1)[0]
        self.assertIn('На пластинке 12″', answer.split('<p>', 1)[1])
        self.assertIn('линейной скорости', answer)
        self.assertIn('при домашнем прослушивании', answer)
        self.assertNotIn('плохую запись', answer)
        self.assertNotIn('треск', answer)

    def test_faq_tab_and_editorial_copy(self):
        self.assertIn('id="faqNav"', HTML)
        self.assertIn('id="faq"', HTML)
        self.assertIn('id="faqManagerLink"', HTML)
        self.assertEqual(HTML.count('class="faq-item"'), 10)
        faq = HTML.split('<section id="faq"', 1)[1].split('</section>', 1)[0]
        self.assertIn('<h2>Как мастерская использует данные?</h2>', faq)
        self.assertEqual(faq.count('<details><summary>'), 10)
        music = faq.split('<article class="faq-item"')[2].split('</article>', 1)[0]
        self.assertIn('Можете ли вы помочь с поиском музыки?', music)
        self.assertIn('из своих источников', music)
        self.assertIn('порядок треков, который вы задали для каждой стороны в конструкторе', music)
        self.assertNotRegex(faq, r"<h2>\d+\.")
        self.assertNotIn('Как мастерская использует данные', HTML.split('<section id="faq"', 1)[0])
        self.assertIn('id="orderConsent"', HTML)
        self.assertIn('id="faqProduction"', HTML)
        self.assertIn('id="faqSpeed"', HTML)
        self.assertIn('Заказ вне очереди» (+25%)', HTML)
        self.assertIn('обе скорости', HTML.lower())
        self.assertIn('согласовываются индивидуально', HTML)
        self.assertIn("Lathe Cut (прямой рез)", HTML)
        self.assertIn("Храните пластинку вертикально", HTML)
        self.assertNotIn("современные заготовки из специального износостойкого", HTML)
        self.assertNotIn("Для наилучшего результата рекомендуем", HTML)
        self.assertIn("Есть вопрос — напишите менеджеру", faq)
        self.assertEqual(faq.count('class="faq-contact-button"'), 2)
        self.assertIn('href="mailto:info@kroogvinyl.ru"', faq)
        self.assertIn('.faq-actions a{', CSS)
        self.assertIn('["faqNav","faq"]', JS)
        self.assertIn('managerLink.href = catalog.manager_url', JS)
        self.assertIn('.faq-contact-button', CSS)
        self.assertIn('margin-inline:auto', CSS)
        self.assertIn('promo-delete', JS)
        self.assertIn('promo-row-actions', CSS)

    def test_clean_navigation_and_no_unwanted_art(self):
        self.assertLess(HTML.index('id="aboutNav"'), HTML.index('id="worksNav"'))
        self.assertNotIn("Твоя пластинка", HTML)
        self.assertEqual(HTML.count('mascot-lilac.svg'), 1)
        self.assertIn('id="avatar" src="/assets/mascot-lilac.svg"', HTML)
        self.assertIn('class="works-text"', HTML)
        self.assertNotIn("brand-mascot", HTML)
        self.assertNotIn('color-disc.mp4', HTML)
        self.assertNotIn("↗", HTML)
        self.assertNotIn("brand-hero", CSS)

    def test_requested_white_violet_background_and_no_black_line_assets(self):
        self.assertIn('id="ambientBg"', HTML)
        self.assertIn('#ambientBg{position:fixed', CSS)
        self.assertNotIn('[data-catalog]', (ASSETS / 'ambient.js').read_text())
        self.assertIn('scaleX(-1)', CSS)
        self.assertIn('white-violet-lines-hq.mp4', HTML)
        self.assertIn('white-violet-bg.png', HTML)
        self.assertTrue((ASSETS / "white-violet-lines-hq.mp4").is_file())
        self.assertTrue((ASSETS / "white-violet-bg.png").is_file())
        self.assertIn('prefers-reduced-motion', (ASSETS / 'ambient.js').read_text())
        self.assertIn('preload="none"', HTML)


if __name__ == "__main__":
    unittest.main()
