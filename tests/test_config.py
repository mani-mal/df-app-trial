from reading_list import config


class TestDbPath:
    def test_argument_wins(self, monkeypatch):
        monkeypatch.setenv("READING_LIST_DB", "from_env.db")
        assert config.db_path("from_arg.db") == "from_arg.db"

    def test_uses_env_var(self, monkeypatch):
        monkeypatch.setenv("READING_LIST_DB", "from_env.db")
        assert config.db_path() == "from_env.db"

    def test_empty_env_var_falls_back_to_default(self, monkeypatch):
        monkeypatch.setenv("READING_LIST_DB", "")
        assert config.db_path() == "reading_list.db"

    def test_spaces_only_env_var_falls_back_to_default(self, monkeypatch):
        monkeypatch.setenv("READING_LIST_DB", "   ")
        assert config.db_path() == "reading_list.db"

    def test_unset_env_var_falls_back_to_default(self, monkeypatch):
        monkeypatch.delenv("READING_LIST_DB", raising=False)
        assert config.db_path() == "reading_list.db"
