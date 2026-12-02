# @winzu/insurance-product-data-spain

Spanish insurance market data for client-side rendering. The package ships
compact JSON (companies, authorised branches, and product analyses) plus
TypeScript types generated from the same Pydantic models as the Python
package [`insurance-product-data-sp`](https://pypi.org/project/insurance-product-data-sp/).

This package is published on npm. New versions are cut from a matching `v*`
git tag by `.github/workflows/release.yml`. See
[docs/BUILDING.md](../docs/BUILDING.md#release-process) for the release
process and the one-time trusted-publisher setup.

## Installation

```bash
npm install @winzu/insurance-product-data-spain
```

The package is ESM-only (`"type": "module"`) and has no runtime dependencies.
Version numbers stay in lockstep with the Python package.

## Usage

### Import JSON from a bundler

```ts
import companies from "@winzu/insurance-product-data-spain/companies.slim.json";
import branches from "@winzu/insurance-product-data-spain/branches.json";
import type { InsuranceCompanySlim, InsuranceBranch } from "@winzu/insurance-product-data-spain/types";

const madrid = companies.filter((company: InsuranceCompanySlim) => company.province === "Madrid");
const life = (branches as InsuranceBranch[]).filter((branch) => branch.category === "life");
```

The full company record is `@winzu/insurance-product-data-spain/companies.json`.
The full product catalogue (including analyses) is
`@winzu/insurance-product-data-spain/products.json`. To keep a homepage
light, prefer `companies.slim.json`, `branches.json`, and
`products/index.json`, and lazy-load one company when the user opens a product
page:

```ts
import type { InsuranceProduct } from "@winzu/insurance-product-data-spain/types";

const products: InsuranceProduct[] = await import(
  "@winzu/insurance-product-data-spain/products/by-company/C0058.json"
).then((module) => module.default);
```

### Fetch from jsDelivr (no bundler)

jsDelivr serves published npm packages. Replace `0.1.0` with the version you
use (the same number as the Python package):

```ts
const base = "https://cdn.jsdelivr.net/npm/@winzu/insurance-product-data-spain@0.1.0/dist";

const slim = await fetch(`${base}/companies.slim.json`).then((response) => response.json());
const mapfre = await fetch(`${base}/products/by-company/C0058.json`).then((response) => response.json());
```

`dist/manifest.json` lists every file with its byte size and SHA-256, plus
entity counts and the git commit the payload was built from.

### Optional helper

The package root export is a small, dependency-free ESM helper:

```ts
import { loadCompaniesSlim, getCompany, loadProductsByCompany } from "@winzu/insurance-product-data-spain";

// Browser: fetches from jsDelivr for this package version.
const companies = await loadCompaniesSlim();
const mapfre = await getCompany("C0058");
const products = await loadProductsByCompany("C0058");

// Node, or a custom CDN / local path:
await getCompany("C0058", {
  baseUrl: "https://cdn.jsdelivr.net/npm/@winzu/insurance-product-data-spain@0.1.0/dist",
});
```

In Node, omitting `baseUrl` reads the JSON files shipped next to the helper.
A bundler can still import the JSON modules directly and skip the helper.

## Types

Generated typings live at `@winzu/insurance-product-data-spain/types`
(`InsuranceCompanyDetails`, `InsuranceCompanySlim`, `InsuranceBranch`,
`InsuranceProduct`, `ProductAnalysis`, `NpmManifest`, and the supporting
models). They are produced from `model_json_schema()` on the Pydantic models,
using Python field names (`company_key`, not the DGSFP alias `clave`).

## Aggregates

For charts and maps the package ships ten small, flat datasets under
`aggregates/<name>.json`. Each has its own `exports` entry, generated row types, and a
record in `manifest.json` (`aggregates.<name>`: `generated_at`, `suppression_threshold`,
`rows`, `suppressed_rows`, `source`, `bytes`, `sha256`). Together they are about 215 kB
raw and about 16 kB gzip.

```ts
import byProvince from "@winzu/insurance-product-data-spain/aggregates/distributors_by_province.json";
import { loadAggregate } from "@winzu/insurance-product-data-spain";

const rows = await loadAggregate("companies_by_branch"); // typed per dataset name
const visible = byProvince.filter((row) => !row.suppressed); // count is a number here
```

| Dataset | Row keys (plus `count`) | Source | Suppressed |
| --- | --- | --- | --- |
| `distributors_by_province` | `province_ine`, `mediator_class`, `person_type` | distributors | yes |
| `distributors_by_year` | `year`, `mediator_class`, `person_type` | distributors | yes |
| `distributors_by_province_period` | `province_ine`, `period`, `person_type` | distributors | yes |
| `distributors_by_insurer` | `company_key`, `known_company`, `person_type` | distributors | yes |
| `distributors_by_scope` | `operation_scope`, `mediator_class` | distributors | yes |
| `companies_by_country` | `country_of_origin` | companies | no |
| `companies_by_province` | `province_ine` | companies | no |
| `companies_by_authorization_year` | `year`, `country_group` | companies | no |
| `companies_by_branch` | `branch_code`, `status` | companies | no |
| `branch_approvals_by_year` | `year`, `branch_code` | companies | no |

Conventions:

- **Keys are codes.** `province_ine` is the two-digit, zero-padded INE province code
  (`"28"` for Madrid), the same id `es-atlas` uses for its provinces. `company_key`
  joins to `companies.json`; `branch_code` joins to `branches.json` (code `22` is
  reinsurance and is not in `branches.json`). A `null` key means the registry value is
  missing or, for provinces, not recognised. Unrecognised spellings are listed in
  `unmapped_province_values` in the manifest (currently none).
- **`person_type`** is `natural`, `legal` or `unknown`, derived from the mediator
  class: `... PF` and `... Persona Física` are natural; `... PJ`, `... Persona Juridica`,
  `... RJ`, banca-seguros classes are legal; a missing class is unknown.
- **Periods** in `distributors_by_province_period` are registration-year bands:
  `<2000`, `2000-2009`, `2010-2014`, `2015-2019`, `2020+`. Province by year by class is
  deliberately not published: it would suppress most cells.
- **Counts per insurer** (`distributors_by_insurer`) count each distributor once per
  insurer. Contracts whose insurer key is not in `companies.json` (other entity types,
  older keys) keep their key with `known_company: false`. Distributors with no contract
  are not counted there. `fechaAlta` on agency contracts is always `0001-01-01`, so it is
  ignored.
- **Branch datasets** count each insurer and branch once, even if the registry lists
  several modalidades. `branch_approvals_by_year` uses the earliest approval date.

### Suppression

Distributor datasets use a small-cell rule (k-anonymity style). A cell with
`0 < count < k` is kept, with `count: null` and `suppressed: true`; cells with no
distributors are absent. The default is `k = 5`; build with `--suppression-threshold` or
`IPDS_SUPPRESSION_THRESHOLD` to change it. The value in use is in `manifest.json`.
Insurer datasets describe legal entities in a public register and are not suppressed;
their rows have no `suppressed` field.

Suppression is a guard against casual re-identification, not a formal privacy
guarantee. It is primary suppression only: a reader who combines several datasets
can sometimes bound a suppressed cell. Do not sum `count` as if suppressed cells were
zero when you need exact totals.

### Time series are survivors-only

The registry lists only entities that are active today. There are no deregistrations
and no historical snapshots, so year series (`distributors_by_year`,
`companies_by_authorization_year`, `branch_approvals_by_year`) show when today's
entities were registered, not how the market changed over time. Registration years
before 2007 are sparse and 2007 spikes (about 7,400 registrations), which looks like a
registry artefact rather than market growth; do not read it as one. Province is missing for about 5% of
distributors and for most EU insurers, which operate from abroad (use
`companies_by_country` for those).

## Data scope

The default payload includes:

- **Companies** — full records and a slim listing file
- **Branches** — the DGSFP ramos (life / non-life)
- **Aggregates** — anonymous counts of insurers and distributors (see above)
- **Products** — catalogue index, per-company files, and a combined
  `products.json`, each with the structured analysis when one exists

It does **not** include, by default:

- **Distributors / mediadores.** About 41,000 of the ~57,000 rows are natural
  persons, with names and addresses. The generator flag
  `--include-distributors=legal-only|all|none` (default `none`) controls this.
  `legal-only` keeps known legal-person mediator classes (for example
  `Agente exclusivo PJ`, `Corredor de Seguros PJ`) and drops natural persons
  and unclassified rows. The anonymous aggregates above are the intended way to
  chart distributors.
- Source markdown, PDFs, `runs.jsonl`, `documents.jsonl`, `gaps.json`,
  quality baselines, or the SQLite database. Those stay in the git repository
  or the Python wheel.

## Attribution

Company, distributor and authorised-branch records come from the public
insurance registry of the Dirección General de Seguros y Fondos de Pensiones
(DGSFP). This package is not an official DGSFP product and is not endorsed by
the DGSFP or the Ministry.

Product analyses are AI-generated summaries of insurer documents. They are not
the insurers' official documents and must not be treated as a substitute for
the original policy terms. Insurer names and trademarks are the property of
their respective owners.

See [NOTICE](./NOTICE) for the full attribution and disclaimer.

## License

Apache License 2.0 — see [LICENSE](./LICENSE).
