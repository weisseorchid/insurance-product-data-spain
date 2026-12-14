# Insurance Product Data - Spain

A pycountry-style Python library providing Spanish insurance market data. Access insurance companies, distributors, branches, and product information with simple, intuitive APIs.

## Installation

```bash
pip install insurance-product-data-sp
```

## Quick Start

```python
from insurance_product_data_sp import companies, distributors, branches, products

# Get a company by key
company = companies.get(company_key="C0001")
print(company.denomination)

# Get a company by NIF
company = companies.get(nif="A28007748")

# Search companies and distributors
active = companies.search(status="Activa")
print(f"Found {len(active)} active companies")
madrid = distributors.search(province="Madrid")
print(f"Found {len(madrid)} distributors in Madrid")

# Iterate over all companies
for company in companies:
    print(f"{company.company_key}: {company.denomination}")

# Work with branches (insurance lines)
branch = branches.get_by_code("09")  # Home insurance
life_branches = branches.list_life()
non_life_branches = branches.list_non_life()

# Work with products
company_products = products.search_by_company("C0737")
product = products.get(product_id="urn:C0737-01")
if product and product.analysis:
    print(f"Product: {product.product_name}")
```

## API Reference

### Data Stores

| Store | Description | Primary Key |
|-------|-------------|-------------|
| `companies` | Insurance companies (aseguradoras) | `company_key` |
| `distributors` | Insurance distributors (mediadores) | `distributor_key` |
| `branches` | Insurance branches/lines (ramos) | `code` |
| `products` | Insurance products with AI analysis | `product_id` |

### Common Methods

```python
# Get by indexed field (returns None if not found)
company = companies.get(company_key="C0001")

# Lookup by indexed field (raises KeyError if not found)
company = companies.lookup(company_key="C0001")

# Search by field (returns every match)
results = companies.search(status="Activa")
madrid = distributors.search(province="Madrid")

# Iteration, length, membership
for company in companies: ...
len(companies)
"C0001" in companies  # True
```

`get()`, `lookup()`, and `search()` accept the searchable fields listed below.
`search()` returns every match; `get()` and `lookup()` return a single record
(the first match by primary key if the field is not unique). An unknown field name raises
`ValueError` listing the valid fields for that store.

| Store | Searchable fields |
|-------|-------------------|
| `companies` | `company_key`, `denomination`, `nif`, `province`, `status` |
| `distributors` | `distributor_key`, `mediator_class`, `name`, `province`, `status` |
| `branches` | `category`, `code`, `name_en`, `name_es` |
| `products` | `company_key`, `fetched_at`, `product_id`, `product_name` |

### Store-Specific Methods

```python
# Companies - synthetic entity resolution
company = companies.resolve("UNKNOWN_KEY")  # Never returns None

# Branches
branches.get_by_code("09")  # Supports "01" and "1" formats
branches.list_life()
branches.list_non_life()

# Products
products.search_by_company("C0737")
products.search_by_branch("09")
```

## TypeScript / npm

A separate data package, `@winzu/insurance-product-data-spain`, is generated
from the same Pydantic models so a frontend can render companies, branches and
product analyses without a backend. Versions stay in lockstep with this Python
package. It is published on npm; new versions are released by merging the
release PR that release-please keeps open. See
[CONTRIBUTING.md](CONTRIBUTING.md#versioning) for the versioning policy and
[docs/BUILDING.md](docs/BUILDING.md#release-process) for the release workflow.

```ts
import companies from "@winzu/insurance-product-data-spain/companies.slim.json";
import { getCompany } from "@winzu/insurance-product-data-spain";
```

Or fetch a single file from a CDN after the package is published:

```text
https://cdn.jsdelivr.net/npm/@winzu/insurance-product-data-spain@0.1.0/dist/products/by-company/C0058.json
```

Distributors are omitted by default (many rows are natural persons with
addresses). The package does ship anonymous, precomputed aggregates of them
(counts by province, year, class and insurer, with small cells suppressed) under
`aggregates/`. Source markdown, PDFs and run logs are never included. See
[npm/README.md](npm/README.md) for usage, types and the data-scope notes.

## For Users

The package ships with a pre-built SQLite database. Simply install and import:

```python
from insurance_product_data_sp import companies, distributors, branches, products
```

## For Maintainers

### Updating Data

```bash
# Install pipeline dependencies (fetchers, PDF conversion, LLM clients)
pip install insurance-product-data-sp[pipeline]

# Sync regulatory data and rebuild database
uv run python -m scripts.lifecycle.ingest.sync_data
```

Narrower extras (`[sync]`, `[ai]`) remain available if you only need part of the pipeline.

See [docs/GENERATING_PRODUCT_POOL.md](https://github.com/weisseorchid/insurance-product-data-spain/blob/main/docs/GENERATING_PRODUCT_POOL.md) for adding product documentation.

## Development

```bash
git clone https://github.com/weisseorchid/insurance-product-data-spain.git
cd insurance-product-data-spain
uv sync --extra dev

uv run python -m scripts.lifecycle.build.build_db
uv run pytest
uv run ruff check .
uv run ruff format .
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full setup, tests and
pre-commit hooks.

### Versioning

The Python and npm packages share one version, declared in
`insurance_product_data_sp/__version__.py`. See
[CONTRIBUTING.md](CONTRIBUTING.md#versioning) for the SemVer policy and
release steps, and [docs/BUILDING.md](docs/BUILDING.md#release-process) for
the workflow and trusted-publisher setup.

## Data sources and attribution

Company, distributor and authorised-branch records come from the public
insurance registry of the Dirección General de Seguros y Fondos de Pensiones
(DGSFP). Product analyses are AI-generated summaries of insurer documents,
not the insurers' official documents. See
[NOTICE](https://github.com/weisseorchid/insurance-product-data-spain/blob/main/NOTICE)
for the full attribution and disclaimer.

## License

Apache License 2.0 - see [LICENSE](LICENSE) for details.
