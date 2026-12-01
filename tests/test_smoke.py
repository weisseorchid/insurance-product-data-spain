"""Quick smoke test for the package."""

from insurance_product_data_sp import branches, companies, distributors, products


def test_companies_smoke():
    """Test that companies data is available and queryable."""
    assert len(companies) > 0, "Companies store should not be empty"
    c = companies.get(company_key="C0737")
    assert c is not None, "Should be able to get company C0737"
    assert c.denomination, "Company should have a denomination"


def test_distributors_smoke():
    """Test that distributors data is available."""
    assert len(distributors) > 0, "Distributors store should not be empty"


def test_branches_smoke():
    """Test that branches data is available and queryable."""
    assert len(branches) > 0, "Branches store should not be empty"
    life = branches.list_life()
    assert len(life) > 0, "Should have life branches"
    non_life = branches.list_non_life()
    assert len(non_life) > 0, "Should have non-life branches"


def test_products_smoke():
    """Test that products data is available and queryable."""
    assert len(products) > 0, "Products store should not be empty"
    company_prods = products.search_by_company("C0737")
    assert len(company_prods) > 0, "Should find products for C0737"


def test_documented_store_examples():
    """The README's main lookup and search examples work on the bundled database."""
    company = companies.get(company_key="C0001")
    assert company is not None
    assert company.denomination

    by_nif = companies.get(nif="A28007748")
    assert by_nif is not None

    assert companies.lookup(company_key="C0001").company_key == "C0001"
    assert "C0001" in companies

    active = companies.search(status="Activa")
    assert len(active) > 0
    assert all(item.status == "Activa" for item in active)

    madrid = distributors.search(province="Madrid")
    assert len(madrid) > 0
    assert all(item.province == "Madrid" for item in madrid)

    resolved = companies.resolve("UNKNOWN_KEY")
    assert resolved.is_synthetic is True

    branch = branches.get_by_code("09")
    assert branch is not None
    assert branches.list_life()
    assert branches.list_non_life()

    product = products.get(product_id="urn:C0737-01")
    assert product is not None
    assert products.search_by_branch("09")
