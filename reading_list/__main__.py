def main() -> None:
    import uvicorn

    from reading_list import config
    from reading_list.app import create_app

    db_path = config.db_path()
    app = create_app(db_path)
    uvicorn.run(app, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
