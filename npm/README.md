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

## Data scope

The default payload includes:

- **Companies** — full records and a slim listing file
- **Branches** — the DGSFP ramos (life / non-life)
- **Products** — catalogue index, per-company files, and a combined
  `products.json`, each with the structured analysis when one exists

It does **not** include, by default:

- **Distributors / mediadores.** About 41,000 of the ~57,000 rows are natural
  persons, with names and addresses. The generator flag
  `--include-distributors=legal-only|all|none` (default `none`) controls this.
  `legal-only` keeps known legal-person mediator classes (for example
  `Agente exclusivo PJ`, `Corredor de Seguros PJ`) and drops natural persons
  and unclassified rows.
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
