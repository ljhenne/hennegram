from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://hennegram:change_me_local_dev_only@localhost:5432/hennegram"
    session_ttl_days: int = 30
    session_cookie_name: str = "hennegram_session"
    cookie_secure: bool = True


settings = Settings()
