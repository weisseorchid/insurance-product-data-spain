import type {
  InsuranceBranch,
  InsuranceCompanyDetails,
  InsuranceCompanySlim,
  InsuranceProduct,
  InsuranceProductIndexEntry,
  NpmManifest,
  ProductAnalysis,
} from "../../npm/dist/types/index.js";
import {
  getCompany,
  loadBranches,
  loadCompaniesSlim,
  loadManifest,
  loadProductIndex,
  loadProductsByCompany,
} from "../../npm/dist/index.js";

export async function renderHome(baseUrl: string): Promise<{
  companies: number;
  branches: number;
  products: number;
  hasAnalysis: boolean;
  denomination?: string;
}> {
  const manifest: NpmManifest = await loadManifest({ baseUrl });
  const companies: InsuranceCompanySlim[] = await loadCompaniesSlim({ baseUrl });
  const branches: InsuranceBranch[] = await loadBranches({ baseUrl });
  const products: InsuranceProduct[] = await loadProductsByCompany("C0058", { baseUrl });
  const index: InsuranceProductIndexEntry[] = await loadProductIndex({ baseUrl });
  const found: InsuranceCompanyDetails | null = await getCompany("C0058", { baseUrl });
  const analysis: ProductAnalysis | undefined = products[0]?.analysis ?? undefined;
  const denomination = found?.denomination ?? companies[0]?.denomination ?? undefined;
  return {
    companies: companies.length || manifest.counts.companies,
    branches: branches.filter((branch) => branch.category === "life").length || branches.length,
    products: products.length,
    hasAnalysis: Boolean(analysis) || index.some((entry) => entry.has_analysis),
    denomination: denomination ?? undefined,
  };
}
