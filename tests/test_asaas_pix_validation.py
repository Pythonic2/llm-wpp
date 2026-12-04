import pytest

from saas.asaas import AsaasError, _invoice_link
from saas.billing_api import _valid_tax_id


@pytest.mark.parametrize("value, expected", [
    ("52998224725", True), ("52998224726", False),
    ("04252011000110", True), ("04252011000111", False),
    ("00000000000", False),
])
def test_brazilian_tax_id_check_digits(value, expected):
    assert _valid_tax_id(value) is expected


def test_invoice_link_allows_only_asaas_https(settings):
    settings.ASAAS_BASE_URL = "https://api.asaas.com/v3"
    settings.ASAAS_ALLOW_PRODUCTION = True
    assert _invoice_link("https://www.asaas.com/i/123456") == "https://www.asaas.com/i/123456"
    assert _invoice_link("https://www.asaas.com/000/i/123456") == "https://www.asaas.com/000/i/123456"
    for url in ("http://www.asaas.com/i/123456", "https://asaas.com.evil.test/i/123456",
                "https://www.asaas.com@evil.test/i/123456", "https://www.asaas.com:8443/i/123456"):
        with pytest.raises(AsaasError):
            _invoice_link(url)
