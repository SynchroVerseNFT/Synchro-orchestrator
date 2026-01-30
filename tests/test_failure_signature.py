from orch.researcher import extract_failure_signature

def test_pytest_signature():
    out = "FAILED tests/test_api.py::test_login - AssertionError\nFile \"tests/test_api.py\", line 42"
    sig = extract_failure_signature(out)
    assert sig is not None
    assert "tests/test_api.py::test_login" in sig.name
    assert "tests/test_api.py:42" in sig.fingerprint

def test_none_signature():
    sig = extract_failure_signature("random text with no clue")
    assert sig is None
