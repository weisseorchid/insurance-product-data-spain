/**
 * Tiny dependency-free loaders for the insurance-product-data-spain payloads.
 *
 * In Node, omitting `baseUrl` reads JSON files shipped next to this module.
 * In the browser, the default base is the jsDelivr URL for this package version.
 * A bundler can also import the JSON files directly from the package exports.
 */

export const VERSION = "__VERSION__";
const PACKAGE_NAME = "@winzu/insurance-product-data-spain";

/**
 * @param {string} [version]
 * @returns {string}
 */
export function getJsdelivrBaseUrl(version = VERSION) {
  return `https://cdn.jsdelivr.net/npm/${PACKAGE_NAME}@${version}/dist/`;
}

/** @returns {string} */
export function getPackageVersion() {
  return VERSION;
}

/** @returns {boolean} */
function isBrowser() {
  return typeof window !== "undefined";
}

/**
 * @param {string} filename
 * @param {string} [baseUrl]
 * @returns {string}
 */
function resolveUrl(filename, baseUrl) {
  if (baseUrl) {
    const base = baseUrl.endsWith("/") ? baseUrl : `${baseUrl}/`;
    return new URL(filename, base).href;
  }
  return new URL(filename, import.meta.url).href;
}

/** @type {Map<string, unknown>} */
const cache = new Map();

/** Drop any in-memory payloads previously returned by the loaders. */
export function clearCache() {
  cache.clear();
}

/**
 * @typedef {object} LoadOptions
 * @property {string} [baseUrl] Base URL or `file:` directory that contains the JSON files.
 * @property {boolean} [refresh] When true, bypass the in-memory cache.
 */

/**
 * @template T
 * @param {string} filename
 * @param {LoadOptions} [options]
 * @returns {Promise<T>}
 */
export async function loadJson(filename, options = {}) {
  const baseUrl = options.baseUrl ?? (isBrowser() ? getJsdelivrBaseUrl() : undefined);
  const url = resolveUrl(filename, baseUrl);
  if (!options.refresh && cache.has(url)) {
    return /** @type {T} */ (cache.get(url));
  }
  const data = url.startsWith("file:") ? await readFileJson(url) : await fetchJson(url);
  cache.set(url, data);
  return data;
}

/**
 * @param {string} url
 * @returns {Promise<unknown>}
 */
async function fetchJson(url) {
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`Failed to load ${url}: ${response.status} ${response.statusText}`);
  }
  return response.json();
}

/**
 * Node's fetch does not support `file:` URLs, so read packaged JSON from disk.
 *
 * @param {string} url
 * @returns {Promise<unknown>}
 */
async function readFileJson(url) {
  const { readFile } = await import("node:fs/promises");
  const { fileURLToPath } = await import("node:url");
  return JSON.parse(await readFile(fileURLToPath(url), "utf8"));
}

/** @param {LoadOptions} [options] */
export function loadManifest(options) {
  return loadJson("manifest.json", options);
}

/** @param {LoadOptions} [options] */
export function loadCompanies(options) {
  return loadJson("companies.json", options);
}

/** @param {LoadOptions} [options] */
export function loadCompaniesSlim(options) {
  return loadJson("companies.slim.json", options);
}

/**
 * @param {string} key
 * @param {LoadOptions} [options]
 */
export async function getCompany(key, options) {
  const companies = await loadCompanies(options);
  return companies.find((company) => company.company_key === key) ?? null;
}

/** @param {LoadOptions} [options] */
export function loadBranches(options) {
  return loadJson("branches.json", options);
}

/**
 * @param {string} code
 * @param {LoadOptions} [options]
 */
export async function getBranch(code, options) {
  const branches = await loadBranches(options);
  const exact = branches.find((branch) => branch.code === code);
  if (exact) {
    return exact;
  }
  if (/^[0-9]$/.test(code)) {
    return branches.find((branch) => branch.code === `0${code}`) ?? null;
  }
  if (/^0[0-9]$/.test(code)) {
    return branches.find((branch) => branch.code === code.slice(1)) ?? null;
  }
  return null;
}

/** @param {LoadOptions} [options] */
export function loadProducts(options) {
  return loadJson("products.json", options);
}

/** @param {LoadOptions} [options] */
export function loadProductIndex(options) {
  return loadJson("products/index.json", options);
}

/**
 * @param {string} companyKey
 * @param {LoadOptions} [options]
 */
export function loadProductsByCompany(companyKey, options) {
  return loadJson(`products/by-company/${companyKey}.json`, options);
}

/**
 * @param {string} productId
 * @param {LoadOptions} [options]
 */
export async function getProduct(productId, options) {
  const products = await loadProducts(options);
  return products.find((product) => product.product_id === productId) ?? null;
}

/**
 * Load distributor records. This file is only present when the package was
 * built with `--include-distributors=legal-only` or `all`.
 *
 * @param {LoadOptions} [options]
 */
export function loadDistributors(options) {
  return loadJson("distributors.json", options);
}

/**
 * Load one anonymous aggregate dataset from `aggregates/<name>.json`. Distributor
 * counts below the suppression threshold are `null` with `suppressed: true`.
 *
 * @param {string} name Dataset name, e.g. `distributors_by_province`.
 * @param {LoadOptions} [options]
 */
export function loadAggregate(name, options) {
  return loadJson(`aggregates/${name}.json`, options);
}
