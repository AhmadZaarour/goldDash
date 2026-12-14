# goldDash backend

FastAPI API with independent Factory and Showroom cash, stock, production and profit,
plus gold-shop catalog, purchases, barcoded inventory, supplier gold/USD
obligations, customer cash sales, returns, transfers, and cash reconciliation.
See [business rules and API contract](docs/business-rules.md) for endpoint details,
roles, amounts, and supported workflows.

## Choose workspaces for a client

Set one value for `WORKSPACE_MODE` in the **backend** environment or `.env`.
Restart the API and reload open browsers. All modes use the same frontend build
and database schema.

| Value | Admin access | Staff roles |
| --- | --- | --- |
| `both` (default) | Showroom, Factory, unassigned history and combined reports | Cashier and employee |
| `showroom` | Showroom only, including piece purchases, sales and returns | Cashier |
| `factory` | Factory only, including production and supplier sales | Employee |

Single-workspace installations keep bulk purchases, servicing, stock transfers
between locations, and the active workspace's own reports. They disable internal
trade, transfers between workspaces, unassigned history, combined reporting and
the two reset tools that clear data across both workspaces. Staff whose role
belongs to a disabled workspace cannot sign in or use existing tokens.

Use a separate database, Redis instance, signing key and photo directory for
each client. Changing mode preserves existing data, including shared catalogs
and contacts. It does not split an existing business into separate clients.
Before narrowing an existing installation, reconcile any outstanding internal
trade and pending receipts in combined mode. Run the full test suite with
`WORKSPACE_MODE=both` and disposable test resources.

## Local development

Requires Python 3.12 or 3.13, uv, Docker and Docker Compose.

```sh
uv sync --frozen
# Create .env from .env.example if it does not already exist.
docker compose up -d --wait
# Once: create the separate test database.
docker compose exec -T postgres createdb -U goldshop goldshop_test
uv run alembic upgrade head
uv run python -m app.cli  # Bootstrap the first administrator interactively.
uv run uvicorn app.main:app --reload
```

Set a random SECRET_KEY in your local .env; do not use the example placeholder.
No default administrator credentials are provided. Interactive API documentation
is served at `/docs`, and the machine-readable contract at `/openapi.json`.
`GET /health` checks the application process. `/ready` requires the expected
Alembic revision in PostgreSQL and a working Redis connection.

For a browser frontend, set CORS_ORIGINS to a JSON list of exact origins, for
example `["http://localhost:5173"]`. The default is an empty list. Bearer tokens
use the Authorization header; cross-origin cookies are not required.

## Verification

```sh
uv run pytest -q
uv run alembic check
```

Tests use TEST_DATABASE_URL and TEST_REDIS_URL, clear test state, and exercise
Alembic rather than create_all. Use a separate PostgreSQL database with `test` as
a name component and select a different Redis database number from REDIS_URL.
Never point the tests at development or business data.
The migration replay test creates and drops a uniquely named temporary database;
the test PostgreSQL role needs CREATEDB. Coverage must remain at least 80%.

## Continuous integration

GitHub Actions checks pull requests and pushes to `test`, `test-features`, `main` and `master`.
It runs the backend on Python 3.12/3.13 with disposable PostgreSQL/Redis services,
verifies migrations and 80% minimum coverage, builds/tests the frontend on Node.js
24, and runs desktop/mobile Playwright checks. The **CI passed** status combines
all results for branch protection and the later deployment gate.
See [CI setup and reports](docs/ci.md) for activation and debugging.

## Deployment

1. Use a managed/restricted PostgreSQL and Redis service or an equivalent private
   deployment. The provided Compose file is for development.
2. Supply DATABASE_URL, REDIS_URL, a strong
   SECRET_KEY, DEBUG=false, and the frontend's exact CORS_ORIGINS through secure
   environment settings. Do not commit .env or production credentials.
   TEST_DATABASE_URL and TEST_REDIS_URL are only for isolated automated tests;
   they are not required by the deployed API.
3. Take a database backup and verify restoration before upgrades. Run
   `uv run alembic upgrade head` once as the release migration step, then
   `uv run alembic check`. Require HTTP 200 from the candidate release's `/ready`
   before routing traffic to it.
4. Run `uv run uvicorn app.main:app --host 0.0.0.0 --port 8000` behind an HTTPS
   reverse proxy with request limits. The API uses Redis to limit password
   attempts per account and source address. Configure trusted proxy forwarding
   so the server sees the client address. Use `/health` for liveness and keep
   database and Redis ports private.
5. Schedule PostgreSQL backups with retention and restore drills. Keep Redis
   private; losing refresh-token state logs users out and does not lose business
   transactions. If you restrict Redis commands through an ACL, allow `EVAL` for
   atomic refresh-token rotation. Do not downgrade migrations against live
   accounting data without a reviewed recovery plan and backup.

Printing, supplier invoice return documents, and bank workflows remain separate
integrations. Shop cash expenses and withdrawals are supported. Item photos can
use authenticated local uploads or an existing external image URL.

## Frontend

The bilingual English/Arabic React frontend is in [frontend](frontend/README.md).
Start the API, then run `npm ci && npm run dev` in `frontend/`. Printer integration
remains deferred. Phone photos use authenticated local storage; mount and back up
`ITEM_IMAGE_DIR` before deployment.

## Development data reset

This tool requires combined mode because it clears both workspaces.

To show the admin-only **Clear all development data** button at the bottom of
Overview, explicitly configure a disposable development installation and restart
the API:

```dotenv
APP_ENVIRONMENT=development
ENABLE_DEV_RESET=true
```

The button requires typing `CLEAR DEVELOPMENT DATA`. It deletes business records
(catalog, suppliers/customers, inventory, trades, settlements, cash history and
retry receipts) and generated uploaded item photos. It preserves all staff
accounts, login sessions and the migrated database schema. Stop other development
activity before resetting. Unrelated files in photo storage are preserved; a
cleanup warning is shown if any generated photos cannot be removed.

Reset is disabled by default and remains disabled when `APP_ENVIRONMENT` is
`production` or `test`, even if `ENABLE_DEV_RESET=true`. Do not enable it against
business data. This feature does not reset PostgreSQL/Redis services or delete
`.env` settings. No data is cleared merely by enabling or displaying the button.

## Delete workspace data

This tool is available only in combined mode.

Apply `uv run alembic upgrade head` to the target database. Set
`ENABLE_WORKSPACE_DELETION=true` in the API deployment settings and restart or
redeploy the API. Any active administrator can use the action when enabled.
It is disabled by default.

Tell staff to stop entering data. Create an off-system backup of the database
and managed photo storage, verify that it can be restored, and keep its
reference. GoldDash records the reference supplied by the administrator.

An administrator can open **Delete workspace data** at the bottom of Overview, enter
the backup reference and their current password, and type
`DELETE WORKSPACE DATA`. This clears Factory, Showroom and unassigned business
records together, including location and gold quote settings. Staff accounts,
sessions, the schema and the deletion audit are preserved. Inventory numbers
continue from their previous sequence to avoid reusing barcode IDs.

GoldDash then deletes the managed photos recorded by the reset. If storage
cleanup is interrupted, an administrator can resume it from Overview. Unrelated
storage objects and external image URLs are outside the deletion scope.

## Live prices and converted supplier debt

The dashboard uses authenticated `/api/v1/gold-price`; allow backend HTTPS egress
to `api.gold-api.com`. Redis coordinates a 30-second quote cache and failure
cooldown across workers. Provider/cache failures show stale or unavailable prices
without bypassing the shared cache. Admins can use **Gold quote settings** on
Overview to set a manual USD-per-ounce quote or resume live pricing for the
current workspace.

Apply `uv run alembic upgrade head` before starting this version. This migrates
purity values to exact decimals, records historical 24K-equivalent debt snapshots,
and adds purchase/photo/cash fields. Original ledger amounts and item costs remain.
The frontend and backend purchase contract must be upgraded together. New item
purchases require `total_gold_charge_grams` equal to their total physical weight.

Supplier repayments support other purities and manually priced cash substitution.
Cashiers/admins can buy walk-in bulk gold with an immediate drawer payment and no
customer/supplier identity. See `docs/business-rules.md` for formulas and contracts.

Supplier purchases now accept individual pieces only. Their gold price per gram
is calculated on confirmation from a fresh cached quote at each piece's purity;
the quote time and calculated prices are retained. Supplier bulk repayment uses
the settlement flow. The former supplier bulk purchase POST returns 410, while
historical invoices remain readable.

For initial bulk balances, enter 0 USD in Customer bulk purchase. This records
opening stock without requiring drawer cash or creating cash/supplier entries.
Apply migrations before running this version (`uv run alembic upgrade head`).

Automatic per-gram market rates now cover customer sales, customer bulk purchases
(including opening stock) and supplier bulk sales as well as supplier item invoices.
Actual payment and final selling totals stay manual. New trades use a fresh
live quote or the saved manual quote. Completed records retain their prices.
Run `uv run alembic upgrade head`
to add the bulk market-rate snapshots and sale quote timestamps before starting.

Item purchase details now distinguish physical grams from `gold_charge_24k`.
The mixed-purity physical-total redistribution has been removed: a 5g 21K piece
has a 4.397g 24K-equivalent charge, not a 5.25g physical charge. Apply migrations
to backfill explicit 24K charges from complete saved invoice/factor snapshots;
original financial fields and ledger entries are preserved.
