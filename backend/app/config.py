from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://proshunya:proshunya@localhost:5432/proshunya"
    alpaca_key_id: str = ""
    alpaca_secret_key: SecretStr = SecretStr("")
    alpaca_feed: Literal["iex", "sip"] = "iex"
    cookie_secure: bool = False
    static_dir: str = ""

    @property
    def alpaca_ready(self) -> bool:
        return bool(self.alpaca_key_id and self.alpaca_secret_key.get_secret_value())


settings = Settings()
