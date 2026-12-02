import type {
  AggregateDatasets,
  AggregateName,
  InsuranceBranch,
  InsuranceCompanyDetails,
  InsuranceCompanySlim,
  InsuranceDistributorDetails,
  InsuranceProduct,
  InsuranceProductIndexEntry,
  NpmManifest,
} from "./types/index.js";

export type { AggregateDatasets, AggregateName, InsuranceBranch, InsuranceCompanyDetails, InsuranceCompanySlim, InsuranceDistributorDetails, InsuranceProduct, InsuranceProductIndexEntry, NpmManifest };

export interface LoadOptions {
  /** Base URL or `file:` directory that contains the JSON files. */
  baseUrl?: string;
  /** When true, bypass the in-memory cache. */
  refresh?: boolean;
}

export declare const VERSION: string;

export declare function getPackageVersion(): string;
export declare function getJsdelivrBaseUrl(version?: string): string;
export declare function clearCache(): void;
export declare function loadJson<T = unknown>(filename: string, options?: LoadOptions): Promise<T>;
export declare function loadManifest(options?: LoadOptions): Promise<NpmManifest>;
export declare function loadCompanies(options?: LoadOptions): Promise<InsuranceCompanyDetails[]>;
export declare function loadCompaniesSlim(options?: LoadOptions): Promise<InsuranceCompanySlim[]>;
export declare function getCompany(key: string, options?: LoadOptions): Promise<InsuranceCompanyDetails | null>;
export declare function loadBranches(options?: LoadOptions): Promise<InsuranceBranch[]>;
export declare function getBranch(code: string, options?: LoadOptions): Promise<InsuranceBranch | null>;
export declare function loadProducts(options?: LoadOptions): Promise<InsuranceProduct[]>;
export declare function loadProductIndex(options?: LoadOptions): Promise<InsuranceProductIndexEntry[]>;
export declare function loadProductsByCompany(companyKey: string, options?: LoadOptions): Promise<InsuranceProduct[]>;
export declare function getProduct(productId: string, options?: LoadOptions): Promise<InsuranceProduct | null>;
export declare function loadDistributors(options?: LoadOptions): Promise<InsuranceDistributorDetails[]>;

/** Load one anonymous aggregate dataset, e.g. `loadAggregate("distributors_by_province")`. */
export declare function loadAggregate<K extends AggregateName>(name: K, options?: LoadOptions): Promise<AggregateDatasets[K]>;
