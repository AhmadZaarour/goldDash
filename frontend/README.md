# GoldDash frontend

React + TypeScript + Vite interface for the existing FastAPI backend. English and
Arabic are available from the language switch; Arabic uses right-to-left layout.
Fonts are bundled locally. No external font or analytics service is required.

## Start

Use Node.js 24 or newer for the frontend build and its bundled barcode decoder.

From the repository root, start PostgreSQL/Redis, apply migrations and bootstrap
an admin as described in the root README. Then run:

```sh
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
```

In another terminal:

```sh
cd frontend
npm ci
npm run dev
```

The development server proxies `/api` to the backend, so no CORS change is needed.
Set `API_PROXY_TARGET` for a different development backend address. For a separate
production API origin, set `VITE_API_BASE_URL` when building and configure the
backend's exact `CORS_ORIGINS`. Never put secrets in VITE-prefixed variables.

## First-release screens

- Login/logout and refresh-token rotation; account data is cleared on logout.
- Overview with actual inventory counts, supplier counts and location cash totals.
- Searchable inventory, photos, item/bulk transfers, returns and transfer history.
- Catalog creation/editing, including item/bulk product classification.
- Multi-piece supplier purchases, customer bulk purchases, barcode-assisted customer
  checkout, sale details and item returns.
- Supplier balances, ledger history, cash/gold settlements and settlement reversal.
- Cash entries, expenses, owner withdrawals and reconciliation reports.
- Servicing and basic admin-only cashier/employee account creation.

Navigation and write controls respect admin/cashier/employee roles. The backend
remains the authority for permissions and business validation. Amounts are kept
as decimal strings; checkout calculations use decimal.js. Retryable operations
retain their key after network errors within the current page session. For an
uncertain sale, keep the form open and choose **Retry sale** to resend the
original checkout. For a purchase or transfer, retry with the same details.

## Photos

Cashiers/admins can use **Take / choose photo** in the item detail dialog. The
browser downsizes the image before upload. The backend strips metadata and saves
a 1,400 × 1,400 JPEG capped at 150 KB, with white padding that preserves the full
photo. It stores the JPEG in private Vercel Blob on Vercel or in
`ITEM_IMAGE_DIR` (default `var/item-images`) on a local server. All photo inputs
resize and compress uploads to at most 4 MiB. The API accepts raw uploads up to
4 MiB on Vercel and 10 MiB elsewhere. JPEG, PNG and WebP are accepted; decoding other phone formats
depends on the browser. Uploaded images are served only to authenticated users.
External image URLs are still supported. Before production, mount ITEM_IMAGE_DIR
on persistent storage and include it in backups alongside PostgreSQL. HTTPS is
required for a secure phone/tablet deployment.

## Check

```sh
npm run build
npm test
npx playwright install chromium
npm run test:e2e
```

If Chromium is already installed, set `CHROMIUM_PATH` instead of downloading it.
Browser tests cover desktop/mobile navigation, Arabic RTL, and cashier visibility
using a mocked API. Backend tests exercise real database and photo behavior.

The additional **real API smoke test** creates a uniquely named temporary
PostgreSQL database, applies migrations, starts dedicated test servers, creates an
ephemeral admin, and uses the browser to perform catalog → purchase → photo → sale
→ expense. It drops that database and stops its own servers afterward:

```sh
# From the repository root. Requires PostgreSQL CREATEDB privilege.
CHROMIUM_PATH=/usr/bin/chromium PYTHONPATH=. .venv/bin/python frontend/scripts/live-smoke.py
```

It uses `TEST_DATABASE_URL` and `TEST_REDIS_URL` with a temporary PostgreSQL database
and a fixed test quote.

## CI

The repository's GitHub Actions workflow runs `npm ci`, `npm test`, `npm run build`
and both Playwright projects on Node.js 24. In CI, Playwright rejects focused tests
and produces HTML/JUnit reports plus failure traces and screenshots. Download the
`browser-reports` artifact from a failed workflow run. See [CI setup](../docs/ci.md)
for the combined status check and the later deployment gate.

## Production

Run `npm ci && npm run build`, serve `dist` over HTTPS, and configure an SPA
fallback to `index.html` for frontend routes. Proxy `/api` to FastAPI, forward the
`Authorization`, `Idempotency-Key`, and `X-Business-Unit` headers, and allow
photo requests up to 11 MB
(the backend enforces a 10 MB source limit). See `nginx.conf.example` for the
routing shape; add your actual TLS/domain configuration. Browser support targets
current Chrome, Edge, Firefox and Safari. Chromium was exercised in this environment;
physical camera devices and Safari require device acceptance testing.

## Development reset button

Admins see **Development tools → Clear all development data** at the bottom of
Overview only when the backend explicitly enables the disposable development
reset. Set `APP_ENVIRONMENT=development` and `ENABLE_DEV_RESET=true` in the backend
and restart it. The typed confirmation clears business records and generated
photos while retaining staff accounts and login access. Canceling performs no
reset; successful reset reloads dashboard data. This control stays hidden when
disabled and is never shown to cashiers or employees. Backend guards apply even
to direct API calls. Keep it disabled outside disposable development systems.

## Piece cost reference

The inventory table and piece details show physical weight and the recorded
acquisition cost. At customer checkout, each selected piece shows its gold value
at the active customer selling quote plus its making charge. This reference
updates with the quote in the open form. The cashier enters the final selling
price separately.

## Updated purchase and settlement workflows

Overview shows the cached USD gold quote for an ounce and 18K/21K/24K grams,
including its timestamp and stale status. The browser calls only our API.

Item purchases show one calculated invoice gold-charge total, read-only live
gold prices by piece purity, and camera/upload controls on each line. Photos are staged, previewed, then attached atomically when
the purchase succeeds. Supplier gold debt is shown in 24K equivalent. The payment
form separately shows physical gold, cash against gold debt and USD making charges;
the editable USD-per-24K-gram rate is suggested from a fresh quote once.

The Purchases screen also offers Customer bulk purchase to admins and cashiers.
No customer record is required; the total paid leaves the selected drawer and
bulk weight enters its selected stock bucket together.

Supplier bulk purchase has been removed from Purchases. Supplier purchases are
item invoices; gold repayments remain in Supplier settlements. Item purchase price
inputs have been removed: the form previews live prices and the server locks the
current quote on confirmation. Purchases require a fresh quote; successful retries
retain the original recorded price.

Customer bulk purchases also accept 0 USD to create opening bulk inventory without
cash availability, a cash movement or a supplier obligation. The entry is marked
as opening stock in its stored source.

All four supported trade forms now show automatically calculated, read-only gold
prices by purity: supplier item purchases, customer bulk/opening-stock purchases,
customer item sales and supplier bulk sales. Payment totals and final selling
prices stay manual. Bulk purchase cost per gram still means actual payment divided
by weight; its separate gold-rate snapshot is the market reference. Every new
trade requires a fresh quote, while completed records and returns retain their
original prices. Trade details display recorded per-gram prices.

Purchase details and piece cost references label 24K-equivalent gold charges
separately from physical weight. Mixed-purity invoices no longer redistribute
physical grams across pieces. The migration restores the explicit 24K display for
prior invoices with recorded conversion factors while preserving their original
financial fields.


## Factory and Showroom

Use the Workspace selector to enter your assigned business unit. Admins can assign
staff access on Staff accounts. Showroom handles supplier piece purchases and
customer checkout. Both units buy bulk. Factory has Production and Supplier sales.
Opening balances seeds each unit's drawer and valued bulk independently; later
additions, corrections and paired transfers remain in its audit history. Production
reserves raw input, records named steps and measured remaining weights/scrap by
purity, and calculates loss in 24K equivalent. Finishing adds weight to finished
stock; Factory does not register individual pieces. **Factory gold inventory**
shows raw and finished balances and allows explicit finished opening balances.
Supplier sales enter weight and making charge per physical gram for each purity.
Factory / Showroom account records internal supplies by weight; Showroom registers
individual pieces and photos from pending receipts in Inventory. Actual gold/cash
moves on payment under the existing repayment rules. Workspace
reports offer separate margins and combined profit excluding internal trade.
Unassigned history lets admins explicitly classify pre-migration records.
See the root business-rules document for cost, conversion and cutover details.


## Camera barcode scanning

Customer sales include **Scan barcode** after choosing a location. The camera
prefers the rear lens; operators can select another detected camera. A successful
scan closes the camera, looks up an available piece in the current workspace and
location, and adds it once. Final price entry and sale confirmation remain manual.
Changing the sale location cancels a pending barcode lookup. Manual barcode entry
is available alongside the camera button.

Servicing intake generates a unique `SV…` barcode automatically. Staff enter only
optional notes and a work status (**In progress** or **Finished**). After saving,
the service details display the generated barcode. Staff can scan or manually
look up an existing job to update it.

**Service sale**, available to admins and cashiers in both Sales and Servicing,
looks up a job using the camera or manual barcode entry. Enter the amount collected
in **Cost (USD)** and submit. A single active location is selected automatically;
otherwise choose the drawer location. Only finished, unpaid jobs can be checked out.
Payment creates a saved service sale and one cash entry in the active workspace.
Paid jobs cannot be edited or collected twice. Service income appears separately
in drawer summaries and monthly reports; operating expenses remain separate.
Old customer links, barcodes and cost estimates are retained without creating
payments. The migration preserves each original status in `legacy_status` and maps
completed/finished/delivered/done to Finished, other statuses to In progress.

Camera access requires a secure browser context: use HTTPS on phones/tablets;
localhost works for desktop development. Plain HTTP to a LAN address does not
provide camera access. The scanner handles denied permissions, missing/busy cameras
and retries. It stops camera tracks after a read, on close, when switching cameras,
when the page is backgrounded and when its screen is unmounted. Returning to a
backgrounded scanner requires an explicit retry.

Supported formats include Code 128, Code 39, Code 93, EAN-13/8, UPC-A/E and ITF.
Customer sales also accept QR labels containing a generated showroom item barcode.
The decoder is loaded on demand from the app's own assets and processes frames
locally. Camera frames are not uploaded or saved. Scanned values retain their case
and internal characters; empty, control-character and over-50-character values are
rejected.

Browser tests supply Code 128, Code 93, and QR frames through a simulated camera.
They exercise the actual decoder, lookup, repeated scans and camera controls on
desktop and mobile Chromium. Before deployment, test focus, lighting, permission
prompts and printed label readability on the staff's actual phones and tablets.

## NIIMBOT K3 inventory labels

Open **Print label** after saving a showroom piece purchase or registering
received factory pieces. Use **Reprint label** in **Inventory → Piece details**.
The label prints a six-digit Interleaved 2 of 5 barcode for item IDs up to
99,999. It encodes the saved piece's ID with a check digit. At 203 dpi, its
narrow bars use two printer dots and the barcode with quiet zones fits the
20 mm side of the face. Customer Sale resolves the label at the piece's location.
Items with higher IDs print their full inventory barcode in Code 93.

The first-run setup uses the shop's 48 × 30 mm NiimBlue layout at 203 dpi.
The 20 × 10 mm face is prefilled at 1 mm from the left and 2.5 mm from the
top, estimated from the barcode in the preview. Check these offsets on the
first printed tag. Match the paper type and density to the NiimBlue print
dialog. GoldDash centers the barcode on the face and saves the setup in the
browser. Tap **Connect printer** and select the K3. While it stays connected,
**Print label** sends the label with one tap. If a print stops, check the
physical labels and reprint missing pieces from **Piece details**.

For fold-over tags with two printable ends, enable **Print piece details on
second face** in **Printer settings**. Adjust the second face's left and top
offsets to fit your tag. The 48 × 30 mm preset starts the second face 15 mm below
the barcode face. Each label prints the saved physical weight, karat, and making
rate in USD per gram. Showroom pieces received by weight use the rate from the
factory invoice. Older piece-level records use the saved making total divided
by physical weight. Check the alignment with one label before printing a batch.

Use HTTPS on the phone. Android Chrome provides Web Bluetooth. On iPhone,
Safari needs a Web Bluetooth bridge, such as [beacio](https://beacio.com/setup)
on iOS 26.2 or later. Bluetooth and the tag layout should be verified with an
actual print from GoldDash on each phone before using it for a batch.


## Customer buying and selling adjustments

On **Overview → Live gold price → Customer price adjustments**, admins can set
separate signed USD-per-ounce adjustments for buying from customers and selling
to customers. Each workspace starts at zero. Use a negative value for a deduction.
The dashboard displays customer buying and selling ounces and gram rates beside
the market quote; switching workspaces loads that workspace's settings.

Customer sale and bulk-buy forms display their respective adjusted gram rates.
Enter actual payment totals independently. Saved trade details show the market
ounce, adjustment and applied ounce, and retain the original per-gram rate after
configuration changes. A nonpositive adjusted ounce makes the affected customer
price unavailable until the adjustment is corrected. Apply `alembic upgrade head`
for the new settings and snapshot columns before starting the updated frontend.
