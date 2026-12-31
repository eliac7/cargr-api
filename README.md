# Car.gr API

Unofficial, browser-backed FastAPI for [car.gr](https://www.car.gr) listings covering **cars and motorcycles**.

It uses the internal same-origin JSON endpoints that car.gr's own Nuxt frontend calls, instead of scraping HTML:

- `GET /api/classifieds/search/results/` — search results and pagination
- `GET /api/classifieds/search/facets/` — full filter schema, counts, selected state and sort options
- `GET /api/classifieds/{id}/` — listing details
- `GET /api/classifieds/query/` — search suggestions

By default (`CARGR_TRANSPORT=http`) requests go over plain HTTP with a locally persisted session, so **no browser process runs at rest**; a short-lived browser session starts on demand only when car.gr requires it. The original headed/offscreen Chrome transport remains available with `CARGR_TRANSPORT=browser`.

> **Breaking v2:** the old HTML-scraping API (`/api/search`, `/api/car/{id}`) and its response shapes were removed. Search now returns a typed paginated envelope under `/api/v2/...`.

---

## Features

- **Cars and motorcycles** (`cars` → category `15001`, `bikes` → category `15002`)
- **Facet-driven filters**: discover every supported filter, allowed values, range bounds and sort options from `/api/v2/{vehicle_type}/filters`
- **All car.gr filter parameter forms**:
  - multi-select repeated params (`fuel_type=1&fuel_type=2`)
  - range bounds (`price-from=5000&price-to=10000`) and exact values (`price=10000`, `doors=5`)
  - make/model validation via `/makes` and `/makes/{make_id}/models`
  - body/category subtypes through `category` (and car.gr aliases `subcategory`, `c`, `ca`)
  - postcode/distance, grouped finance/leasing params, boolean and text filters
- **Typed pagination envelope** with promoted-placement handling
- **Car and bike detail** with specifications, key features, extras, photos, seller and location
- **TTL caching** with stale-on-error for schema-like data, and cache invalidation via `refresh=true`
- **Clear errors**: `422` filter validation details, `404` listing not found, `502` upstream error, `503` blocked/transport unavailable
- **Built-in MCP server** mounted at `/mcp` for AI/tool clients

---

## Requirements & Installation

- Python **3.11+** (Docker uses 3.13)
- A real **Google Chrome** installation (recommended) or Chromium, used on demand (headless by default - no display or visible window needed)
- A desktop display is only required for `CARGR_TRANSPORT=browser`. On a headless Linux host use `xvfb-run` for that mode.
- [`uv`](https://github.com/astral-sh/uv) recommended, or `pip`

```bash
# Install runtime + dev dependencies
uv sync

# Or with pip
pip install -e .
```

If no system Chrome is available, install Playwright's Chromium fallback:

```bash
uv run playwright install chromium
```

The transport defaults to real Chrome (`CARGR_BROWSER_CHANNEL=chrome`) and automatically discovers it on Windows/macOS/Linux. Override with `CARGR_CHROME_EXECUTABLE=/path/to/chrome` if needed.

### Running

```bash
uv run uvicorn main:app --host 127.0.0.1 --port 8000
# or
uv run cargr-api
```

Interactive docs: <http://127.0.0.1:8000/docs> · ReDoc: <http://127.0.0.1:8000/redoc>

---

## Important Limitations

- **car.gr's internal JSON API is undocumented and may change without notice.** These are the endpoints the public website itself uses today.
- **Automated access is disallowed by car.gr's `robots.txt` for `/api/` and is broadly restricted by its Terms of Service.** This project is an unofficial, private-use/low-volume workaround, not an official API and not legal advice. Respect car.gr's terms, keep request rates low (default minimum interval is 0.8s), cache aggressively, and do not use this for bulk scraping or commercial redistribution.
- **car.gr / Cloudflare may challenge automated requests at any time** (including revoking an existing session). The transport recovers on its own with a short-lived on-demand browser run, so the first affected request may take ~5-10s longer. Keep volumes low and cache aggressively.
- **Docker / servers / datacenter IPs:** containers and cloud IPs are commonly blocked by car.gr/Cloudflare. The provided Docker image includes Chromium + Xvfb so it can start, but it is best-effort only; local desktop use with installed Chrome is the supported setup.
- **Fixed upstream page size:** car.gr returns 24 organic rows per page and accepts pages up to 300. `pagination.total` describes organic results; promoted rows can make `items` longer than `per_page` on page 1. The API reports this honestly rather than pretending `per_page` is adjustable.

---

## API Reference

### Vehicle types

```http
GET /api/v2/vehicle-types
```

Returns `cars` and `bikes` with their root category IDs and website paths.

### Filter schema

```http
GET /api/v2/{vehicle_type}/filters
```

Returns the full car.gr filter schema for `cars` or `bikes`: category info, `sort_fields`, and `facets`.

```bash
curl "http://127.0.0.1:8000/api/v2/cars/filters"
curl "http://127.0.0.1:8000/api/v2/bikes/filters"
```

You can pass active filters to get narrowed counts and selected state:

```bash
curl "http://127.0.0.1:8000/api/v2/cars/filters?condition=used&price-from=5000&price-to=15000"
```

Each facet contains:

| Field                           | Meaning                                                                                        |
| ------------------------------- | ---------------------------------------------------------------------------------------------- |
| `name`                          | car.gr facet identifier                                                                        |
| `label`                         | Greek/localised label                                                                          |
| `input`                         | `select`, `range`, `text`, `boolean`, `grouped`, `make_model`, `category`, `postcode_distance` |
| `accepts`                       | Query parameter names accepted for this filter (including `-from`/`-to`, aliases)              |
| `multi`                         | Whether repeated values are allowed                                                            |
| `selected` / `is_selected`      | Current selection normalised by car.gr                                                         |
| `options` / `ranges` / `groups` | Allowed values and counts (shape depends on `input`)                                           |

Always read `/filters` (or `/makes`, `/makes/{id}/models`) rather than guessing make/model/feature IDs. IDs are validated on every search; invalid values return `422`.

#### Makes and models

```http
GET /api/v2/{vehicle_type}/makes
GET /api/v2/{vehicle_type}/makes/{make_id}/models
```

```bash
curl "http://127.0.0.1:8000/api/v2/cars/makes"
curl "http://127.0.0.1:8000/api/v2/cars/makes/13301/models"   # Toyota
```

### Search

```http
GET /api/v2/{vehicle_type}/search
```

**Control parameters**

| Parameter          | Default               | Description                                                                                                                                              |
| ------------------ | --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `page`             | `1`                   | 1-based page number (maps to car.gr `pg`, max `CARGR_MAX_PAGES` / 300)                                                                                   |
| `sort`             | car.gr default (`dm`) | One of the `sort_fields` values: `dm, pra, prd, cr, popularity, red, rea, ma, mid, mia, pod, poa`                                                        |
| `include_promoted` | `true`                | Include promoted placements in `items`. `promoted_count` always reports how many were on the upstream page.                                              |
| `filters_json`     | –                     | JSON object with additional filters for clients that cannot repeat query parameters. Example: `{"condition":"used","fuel_type":[1,2],"price_from":5000}` |

**Filter parameters**

Every facet parameter returned by `/filters` is accepted. In addition:

- **Multi-select:** repeat the parameter: `fuel_type=1&fuel_type=2`
- **Range:** use `X-from` / `X-to` (`price-from=5000&price-to=10000`), or the bare exact value (`price=10000`, `doors=5`) which car.gr treats as the same value for both bounds
- **Category/body subtype:** use `category` with an option ID from the `category` facet. car.gr aliases `subcategory`, `c`, and `ca` are accepted; repeated category values are allowed (the root category is added automatically)
- **Makes/models:** `make=<make_id>` and `model=<model_id>`; `model` requires `make` and must belong to that make
- **Text search:** `q=<text>`
- **Postcode:** `postcode=<5 digits>` with optional `distance=<metres>` (allowed distances come from the `postcode` facet)
- **Booleans:** `true/false/1/0` accepted for boolean filters (`for_dealers`, `with-vat`, `hi`, etc.)
- **Grouped leasing/finance filters:** use the parameter names exposed in the facet (for example `duration`, `lease`, `lease-downpayment`, `yearly-mileage`, `with-vat`; `installments`, `downpayment`)
- **Aliases:** underscores and hyphens are interchangeable in names (`price_from` = `price-from`, `gearbox_type` = `gearbox-type`); `with_price` is accepted for `withprice`

Examples:

```bash
# Used petrol/diesel Toyotas between 5k and 20k, page 2, price ascending
curl "http://127.0.0.1:8000/api/v2/cars/search?make=13301&condition=used&fuel_type=1&fuel_type=2&price-from=5000&price-to=20000&page=2&sort=prd"

# SUVs (body subtype 15218), automatic, with photos
curl "http://127.0.0.1:8000/api/v2/cars/search?category=15218&gearbox_type=automatic&media_types=photo"

# Motorcycles with a price filter
curl "http://127.0.0.1:8000/api/v2/bikes/search?price-from=500&price-to=5000&sort=dm"

# Additional filters as JSON
curl --get "http://127.0.0.1:8000/api/v2/cars/search" \
  --data-urlencode 'filters_json={"condition":"used","fuel_type":[1,2],"price_from":5000,"price_to":10000}'
```

**Response shape**

```json
{
  "vehicle_type": "cars",
  "items": [
    {
      "id": 58980176,
      "position": 1,
      "title": "Renault Clio 2023 1.0 equilibre TCe 90 Xtronic (ΕΛΛΗΝΙΚΟ)",
      "url": "https://www.car.gr/classifieds/cars/view/58980176-renault-clio",
      "vehicle_type": "cars",
      "category": "Κόμπακτ / Hatchback",
      "category_id": 15211,
      "make": "Renault",
      "model": "Clio",
      "year": 2023,
      "price": 12990,
      "price_formatted": "12.990 €",
      "mileage_km": 80000,
      "engine_size_cc": 1000,
      "engine_power_hp": 90,
      "fuel_type": "Βενζίνη",
      "gearbox_type": "Αυτόματο",
      "location": {
        "label": "…",
        "postcode": "14452",
        "latitude": 38.0,
        "longitude": 23.8
      },
      "seller": { "id": 123, "name": "…", "is_dealer": true },
      "is_promoted": true,
      "promotion": { "is_active": true, "tier": "turbo", "days_remaining": 5 },
      "key_features": [
        { "key": "mileage", "label": "Χιλιόμετρα", "value": "80.000 Km" }
      ]
    }
  ],
  "pagination": {
    "page": 1,
    "per_page": 24,
    "total": 152388,
    "total_pages": 6350,
    "max_pages": 300,
    "has_next": true,
    "has_previous": false
  },
  "sort": "pra",
  "applied_filters": { "condition": ["used"], "fuel_type": ["1", "2"] },
  "promoted_count": 3
}
```

- `items` are returned in upstream order. Promoted rows have `is_promoted: true` and `promotion` details; their URLs have tracking query parameters stripped.
- With `include_promoted=false`, promoted rows are removed from `items` (their original `position` is preserved) while `promoted_count` still reflects the upstream page.
- `pagination.total` / `total_pages` describe the organic result set from car.gr. `per_page` is fixed at 24 by car.gr; the API does not expose a page-size parameter.

### Listing detail

```http
GET /api/v2/listings/{listing_id}
```

Works for both cars and motorcycles by numeric listing ID.

```bash
curl "http://127.0.0.1:8000/api/v2/listings/52698153"
```

Returns normalised fields such as `title`, `url`, `vehicle_type`, `category`, `make`, `model`, `year`, `price`, `price_details`, `condition`, `description`, `specifications`, `key_features`, `extras`, `photos`, `videos`, `seller`, `location`, `views`, and `modified_at`. Raw seller JWT/contact tokens are intentionally not exposed.

### Suggestions (autocomplete)

```http
GET /api/v2/{vehicle_type}/suggest?q=toyo
```

Returns car.gr search suggestions. May return `503` if the upstream suggestion endpoint is being challenged.

### Health

```http
GET /health
```

---

## Errors

| Status | Meaning                                                                                                                     |
| ------ | --------------------------------------------------------------------------------------------------------------------------- |
| `404`  | Listing not found                                                                                                           |
| `422`  | Invalid/unknown filter, invalid value, inverted range, missing `make` for `model`, bad `filters_json`, invalid page/sort    |
| `502`  | Upstream car.gr returned an unexpected response/error                                                                       |
| `503`  | Browser transport could not start, Cloudflare/IP block, or challenge did not clear. `Retry-After: 60` on blocked responses. |

Filter validation errors are detailed:

```json
{
  "detail": {
    "message": "Invalid filter parameters.",
    "errors": [
      {
        "param": "price-from",
        "code": "invalid_range",
        "message": "Range for 'price' is inverted: from=10000 > to=5000."
      }
    ]
  }
}
```

---

## Caching

In-process TTL cache keyed by vehicle type + validated filters:

| Data                              | Default TTL | Stale-on-error |
| --------------------------------- | ----------- | -------------- |
| Filter schemas / filtered schemas | 3600s       | yes            |
| Makes/models                      | 3600s       | yes            |
| Search results                    | 120s        | no             |
| Listing details                   | 300s        | no             |
| Suggestions                       | 600s        | yes            |

`/filters?refresh=true` bypasses and invalidates filter/model caches for that vehicle type. Search and detail responses that fail are never cached.

---

## Configuration

Environment variables:

| Variable                                         | Default                   | Description                                                                                                 |
| ------------------------------------------------ | ------------------------- | ----------------------------------------------------------------------------------------------------------- |
| `CARGR_TRANSPORT`                                | `http`                    | `http` = plain HTTP at rest with on-demand browser recovery; `browser` = persistent headed/offscreen Chrome |
| `CARGR_WARM_HEADLESS`                            | `true`                    | Run the on-demand browser headless (no window)                                                              |
| `CARGR_SESSION_PATH`                             | `~/.cargr/session.json`   | Local session storage                                                                                       |
| `CARGR_HTTP_TIMEOUT_S`                           | `30`                      | Per-request timeout for the `http` transport                                                                |
| `CARGR_BASE_URL`                                 | `https://www.car.gr`      | Upstream origin                                                                                             |
| `CARGR_MAX_PAGES`                                | `300`                     | Maximum accepted page number                                                                                |
| `CARGR_BROWSER_CHANNEL`                          | `chrome`                  | Playwright channel; empty = default Chromium                                                                |
| `CARGR_CHROME_EXECUTABLE`                        | auto-detect               | Explicit Chrome executable path                                                                             |
| `CARGR_HEADLESS`                                 | `false`                   | Headless flag for `CARGR_TRANSPORT=browser`; keep it `false` there                                          |
| `CARGR_OFFSCREEN`                                | `true`                    | Move Chrome window offscreen while keeping it headed                                                        |
| `CARGR_BROWSER_NO_SANDBOX`                       | `false` (Docker: `true`)  | Pass `--no-sandbox` to Chromium (needed in containers where userns/sandbox is restricted)                    |
| `CARGR_BROWSER_DISABLE_DEV_SHM`                  | `false` (Docker: `true`)  | Pass `--disable-dev-shm-usage` to Chromium                                                                  |
| `CARGR_BROWSER_DISABLE_CRASHPAD`                 | `false` (Docker: `true`)  | Pass `--disable-crashpad-for-testing` to avoid crashpad handler failures in containers                      |
| `CARGR_LOCALE` / `CARGR_TIMEZONE`                | `el-GR` / `Europe/Athens` | Browser locale/timezone                                                                                     |
| `CARGR_VIEWPORT_WIDTH` / `CARGR_VIEWPORT_HEIGHT` | `1280` / `900`            | Window size                                                                                                 |
| `CARGR_BROWSER_TIMEOUT_MS`                       | `45000`                   | Playwright operation timeout                                                                                |
| `CARGR_NAVIGATION_TIMEOUT_MS`                    | `60000`                   | Page navigation timeout                                                                                     |
| `CARGR_CLEARANCE_TIMEOUT_S`                      | `30`                      | Max wait for Cloudflare page challenge                                                                      |
| `CARGR_MIN_REQUEST_INTERVAL_S`                   | `0.8`                     | Minimum delay between upstream requests                                                                     |
| `CARGR_MAX_RETRIES`                              | `2`                       | Retry attempts for challenge/rate-limit/server errors                                                       |
| `CARGR_RETRY_BACKOFF_S`                          | `2`                       | Backoff base                                                                                                |
| `CARGR_FILTER_TTL_S`                             | `3600`                    | Filter schema cache TTL                                                                                     |
| `CARGR_SEARCH_TTL_S`                             | `120`                     | Search cache TTL                                                                                            |
| `CARGR_DETAIL_TTL_S`                             | `300`                     | Detail cache TTL                                                                                            |
| `CARGR_MAKE_TTL_S`                               | `3600`                    | Makes/models cache TTL                                                                                      |
| `CARGR_SUGGEST_TTL_S`                            | `600`                     | Suggest cache TTL                                                                                           |
| `CARGR_CACHE_MAXSIZE`                            | `512`                     | Cache entry limit                                                                                           |
| `CARGR_WARM_ON_STARTUP`                          | `true`                    | Warm filter schemas in a background task on startup                                                         |
| `HOST` / `PORT`                                  | `127.0.0.1` / `8000`      | Used by `cargr-api` / `cargr.app:run`                                                                       |

---

## Docker

The image installs Chromium and Xvfb and runs headed Chromium inside a virtual display:

```bash
docker build -t cargr-api .
docker run --rm -p 127.0.0.1:8000:8000 cargr-api
```

The API has no built-in authentication (the MCP endpoint at `/mcp` is open too), so do **not** publish port 8000 on a public interface. For local testing on a server, bind it to loopback and use an SSH tunnel:

```bash
docker run --rm -p 127.0.0.1:8000:8000 cargr-api
# from your laptop:
ssh -L 8000:127.0.0.1:8000 user@your-server
```

### Docker Compose (recommended for a VPS)

`docker-compose.yml` builds the image, restarts on failure, adds a healthcheck, persists the clearance session in a named volume (`/data`), and publishes the port on `127.0.0.1` only.

```bash
cp .env.example .env   # optional: edit CARGR_* settings
docker compose up -d --build
docker compose ps
docker compose logs -f cargr-api
curl http://127.0.0.1:8000/health
```

Requires Docker Compose v2.24+ for the optional `.env` file. Stop with `docker compose down` (the `cargr-session` volume is kept). If you expose the API publicly, put it behind a reverse proxy with HTTPS and authentication.

**Caveat:** Docker/cloud/datacenter IPs are frequently challenged by car.gr/Cloudflare. With the default transport the container only needs a browser for the occasional on-demand run (headless, session stored at `CARGR_SESSION_PATH=/data/session.json`); `xvfb-run` serves `CARGR_TRANSPORT=browser`. If upstream is blocked, endpoints return `503` while `/health` still responds.

---

## MCP server

The app mounts an MCP server over HTTP at `/mcp` using the FastAPI operations (`list_vehicle_types`, `get_vehicle_filters`, `get_vehicle_makes`, `get_vehicle_models`, `search_listings`, `suggest_search_terms`, `get_listing_details`):

```json
{ "mcpServers": { "cargr-mcp": { "url": "http://127.0.0.1:8000/mcp" } } }
```

AI/tool clients should call `get_vehicle_filters` first to discover valid parameter names, option values, and marker IDs. For tools that cannot easily express repeated query parameters, pass filters through `filters_json`.

---

## Development & Tests

Tests use recorded fixtures from real car.gr responses; they do not require Chrome or network access:

```bash
uv sync --group dev
uv run pytest
# or
python -m pytest tests
```

Project layout:

```text
cargr/
  app.py           FastAPI factory, routes, error mapping, MCP mounting
  service.py       Caching + validation + mapping orchestration
  transport.py     Persistent headed Chrome/CDP transport and same-origin fetch
  http_transport.py Plain-HTTP transport with on-demand browser fallback
  client.py        Internal car.gr JSON endpoint client
  filters.py       Facet-derived parameter validation
  mappers.py       Raw JSON → Pydantic models
  models.py        Response/domain models
  cache.py         Async TTL cache with stale-on-error
  config.py        Environment settings
  vehicle_types.py Cars/bikes category configuration
  exceptions.py    Domain exceptions
main.py            ASGI entrypoint (`app`)
tests/             Fixtures + unit/API tests
```

---

## Disclaimer

This project is unofficial and not affiliated with car.gr. By using it you are responsible for complying with car.gr's Terms of Service and applicable law. The authors accept no liability for misuse, blocking, or changes to car.gr's private API.
