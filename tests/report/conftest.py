def pytest_configure(config):  # type: ignore[no-untyped-def]
    config.addinivalue_line("markers", "req(id): requirement ID for traceability (NFR-087)")
    config.addinivalue_line("markers", "unit: unit test with no database or network")
