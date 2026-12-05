# Google Sheets accounting

The optional worker mirrors orders every 30 seconds. Failed exchanges retry;
SQLite remains the source of truth and orders do not depend on Google availability.
No bot token or Google private key belongs in this repository.

## Activation

1. In a Google Cloud project, enable Google Sheets API. Create a service account
   with no project roles; create its JSON key. Keep the key private.
2. Share only the accounting spreadsheet with that account's `client_email`, as Editor.
3. In BotHost environment variables set `GOOGLE_SHEETS_ID` to the spreadsheet ID
   and `GOOGLE_SERVICE_ACCOUNT_JSON` to the full JSON key. Restart/update the bot.
4. Check Настройки C12 reads «Подключена» and C13 shows a current Moscow timestamp.
   Create a test order, mark it paid or cancel it and verify the same row updates.
   Do not mark real unpaid orders paid merely to test the connection.

Without both variables the worker is disabled. Google credentials are scoped to
Sheets, not Drive. Do not share other spreadsheets with this service account.
Only one bot process should sync a given database/workbook.

## Layout contract

Заказы row 7 has headers; rows 8–1007 support 1000 orders.
B:H are bot-owned: internal order ID, created Moscow time, pre-discount subtotal,
discount amount, goods total, bot status, payment-marked Moscow time. Y:AB are quantity, print options and
estimated full production cost; AD:AH are promo code, nominal rate, application
status, actual promo discount and total discount. R:X and AC are formulas.
I:Q remain manager inputs. The worker never writes I:X or AC. Use filter views, not sorting/deleting
live rows while a sync runs. Do not manually edit IDs. Blank-ID rows with financial
inputs are skipped. Capacity overflow and duplicate IDs stop the exchange.
 
Unit-cost estimates are read from Себестоимость!C26:C28. They are captured in AB
at the first successful exchange, and are not changed when the model is edited.
The manager can override the cost of a specific order in M. The report uses AC,
the manual override if present, or the captured estimate otherwise. Estimates
include labor and an equipment reserve, so profit is an economic estimate and
not necessarily cash flow. Customer shipping, actual shipping/packing costs,
fees and tax category are still manager entries; enter zero if not applicable.
Do not deduct the startup purchases again as general expenses.

The existing bot does not collect shipping costs, buyer tax category or production
completion, so those remain manual. Payment time means when the manager marked
the order paid. Mark payment on the actual receipt day. A cancelled paid order
retains payment; refunds require explicit date and amount in the spreadsheet.
Tax is a baseline estimate before the NPD deduction; reconcile with «Мой налог».
The workbook supports one receipt and one refund per order. Partial/multiple
payments require a separate payments ledger before relying on it for those orders.
If a sync timestamp is stale, check BotHost logs and credentials. No secret values
or customer details are written to the sync error logs.

Reports 2026 and 2027 use the same order journal and filter by actual order/payment
dates. Promotion data comes from the saved order snapshot and is never recalculated
against the current promo catalog, even after a code is deleted. Quantity discounts
are not stacked with promo codes. Annual reports show promotional and total discounts
on paid orders by payment date, before refunds. The merchandise total already includes
discounts: do not subtract them from profit or record them as a second cash expense.

## Data minimization

Google Sheets receives only accounting fields. Telegram user IDs, customer names,
contacts, addresses, audio/artwork, and tracklists are not included in the exported
payload. The internal order number remains the reconciliation key. Use generic
promotion codes, never a customer's contact details or name as a code. Do not enter
personal information into manual accounting cells. The bot database remains the
source of truth for customer details; this change does not establish compliance
with applicable personal-data rules for the bot itself.
