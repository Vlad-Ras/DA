from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Настройки модуля B. Имена переменных — по deploy/compose.yaml."""

    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    da_auth_dev_mode: bool = False  # True — пропускать без Bearer (X-User-Id) 
    
    # PostgreSQL (роль da_files, схема da_files)
    da_db_host: str = "db"
    da_db_port: int = 5432
    da_db_name: str = "da"
    da_db_user: str = "da_files"
    da_db_password: str = ""
    da_db_schema: str = "da_files"

    # Хранилище (bind mount в /data/files)
    da_files_root: str = "/data/files"
    da_file_quota_bytes: int = 32_212_254_720

    # Адреса соседних сервисов
    da_auth_url: str = "http://admin-security:8080"  # D
    da_core_url: str = "http://core-web:8080"        # A
    da_files_url: str = "http://files:8080"          # B (сам)
    da_public_url: str = "http://localhost:18080"

    # Токены
    da_internal_token: str = ""   # общий внутренний (B→D, проверка X-Service-Token)
    da_a_to_b_token: str = ""     # входящий от A (проверяем на своих эндпоинтах)
    da_b_to_a_token: str = ""     # исходящий в A (если понадобится)

    # Логи
    da_log_level: str = "INFO"


settings = Settings()