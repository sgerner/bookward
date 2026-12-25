from afterword_engine import main
from afterword_engine.database import initialize


def test_shortlist_list_loads_reading_history_once(monkeypatch):
    initialize()
    calls = []
    load = main._load_recommendation_read_context

    def counting(connection=None):
        calls.append(connection)
        return load(connection)

    monkeypatch.setattr(main, "_load_recommendation_read_context", counting)
    main.recommendation_list(status="saved", limit=None, include_imported=True)

    assert len(calls) == 1
