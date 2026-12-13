"""Application configuration."""

from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True
    )

    # Application
    APP_NAME: str = "Book Podcast Research"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = False
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000"
    AUTH_REGISTRATION_CODE: str = ""
    SESSION_COOKIE_SECURE: bool = False

    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///./book_research.db"

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Tavily API
    TAVILY_API_KEY: str = ""

    # Third-party Doubao search; adapter depends on the provider's API contract.
    DOUBAO_SEARCH_API_KEY: str = ""
    DOUBAO_SEARCH_BASE_URL: str = "https://open.feedcoopapi.com"

    # LLM API (OpenAI compatible)
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.openai.com/v1"
    LLM_MODEL: str = "gpt-4-turbo-preview"
    LLM_MAX_TOKENS: int = 4096
    LLM_TEMPERATURE: float = 0.7
    # 推理模型（DeepSeek/Qwen 等）默认关闭思考：思考消耗 max_tokens 且拖慢数倍，
    # 是空正文与任务超时的主因；本平台任务以结构化生成为主，不需要长思考。
    LLM_ENABLE_THINKING: bool = False
    # Writer 可单独升级强模型（最吃智力的一环），不填则用默认 LLM_*。
    WRITER_LLM_API_KEY: str = ""
    WRITER_LLM_BASE_URL: str = ""
    WRITER_LLM_MODEL: str = ""

    # Optional speech key; the SiliconFlow LLM key also works for TTS.
    TTS_API_KEY: str = ""
    TTS_BASE_URL: str = "https://api.siliconflow.cn/v1"
    TTS_MODEL: str = "FunAudioLLM/CosyVoice2-0.5B"

    # 成本核算估算单价（人民币，可按实际供应商账单在 .env 覆盖；#27）
    LLM_PRICE_INPUT_PER_1K_CNY: float = 0.002
    LLM_PRICE_OUTPUT_PER_1K_CNY: float = 0.008
    WRITER_PRICE_INPUT_PER_1K_CNY: float = 0.0  # 0 = 沿用 LLM 单价
    WRITER_PRICE_OUTPUT_PER_1K_CNY: float = 0.0
    TTS_PRICE_PER_10K_CHARS_CNY: float = 0.5
    DAILY_BUDGET_CNY: float = 10.0
    SEARCH_PRICE_PER_QUERY_CNY: float = 0.05

    # Search settings
    MAX_SEARCH_RESULTS_PER_QUERY: int = 10
    MAX_SEARCH_RETRIES: int = 3
    SEARCH_TIMEOUT_SECONDS: int = 30

    # Optional proxy for Goodreads pages; its review API can fall back to direct.
    GOODREADS_PROXY: str = ""

    # Resource limits
    MAX_BOOKS_PER_LIST: int = 100
    MAX_CONCURRENT_SEARCHES: int = 5
    MAX_TASK_EXECUTION_TIME: int = 600

    @property
    def cors_origins_list(self) -> List[str]:
        """Parse CORS origins string into list."""
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",")]


settings = Settings()
