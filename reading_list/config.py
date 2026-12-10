import os

ENV_VAR = "READING_LIST_DB"
DEFAULT_DB = "reading_list.db"


def db_path(argv_path=None):
    if argv_path is not None:
        return argv_path
    env = os.environ.get(ENV_VAR)
    if env is not None and env.strip():
        return env
    return DEFAULT_DB
