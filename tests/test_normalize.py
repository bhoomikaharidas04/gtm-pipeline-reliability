from gtm.normalize import make_account_key, normalize_domain
def test_domain_variants_become_one_domain():
    variants = [
        'https://www.Acme.com/about',
        'acme.com',
        'WWW.ACME.COM',
        ' http://acme.com:8080 ',
    ]
    assert {normalize_domain(v) for v in variants} == {'acme.com'}
def test_empty_input_gives_empty_domain():
    assert normalize_domain('') == ''
    assert normalize_domain(None) == ''
def test_same_domain_gives_same_key():
    assert make_account_key('acme.com') == make_account_key('acme.com')
def test_different_domains_give_different_keys():
    assert make_account_key('acme.com') != make_account_key('acme.de')