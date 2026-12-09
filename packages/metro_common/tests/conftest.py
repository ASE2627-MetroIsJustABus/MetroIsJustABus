def pytest_configure(config):  # type: ignore[no-untyped-def]
    config.addinivalue_line("markers", "unit: unit tests (no database, no network)")
    config.addinivalue_line("markers", "req(id): requirement ID for traceability (NFR-087)")
