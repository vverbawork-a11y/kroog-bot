FROM python:3.11-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PORT=3000 KROOG_AUTOUPDATE=1
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY autodeploy.py vendor_tinytag.py recovery.py offsite.py print_labels.py postal_checkout.py postal_setup.py ozon_checkout.py admin.py artwork.py browser_downloads.py delivery_balances.py colours.py calculator.py cdek.py cdek_setup.py cdek_shipping.py ozon_delivery.py config.py database.py keyboards.py main.py order.py account_links.py drafts.py promo_recipients.py promotions.py robopay.py npd_client.py receipts.py finance.py numbering.py profiles.py reservations.py verification.py website.py review_media.py shop.py sheets_sync.py texts.py vinyl_previews.py ./
COPY miniapp/ ./miniapp/
COPY photos/ ./photos/
COPY templates/ ./templates/
EXPOSE 3000
CMD ["python", "autodeploy.py"]
