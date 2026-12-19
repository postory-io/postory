"""Reference tables for dropdown options."""

from typing import Optional

from sqlalchemy import Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AIModel(Base):
    """AI model options (opus, chatgpt, gemini, kimi, grok)."""

    __tablename__ = "ai_models"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    version: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    is_disabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    provider: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    api_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    # OpenRouter reasoning effort for this model ("none"/"minimal"/"low"/
    # "medium"/"high"/"xhigh"/"max" — which subset is valid depends on the
    # provider). NULL = the provider's lowest supported effort — see
    # app/agents/model_config.py, which is the only consumer.
    reasoning_effort: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Mode(Base):
    """Generation mode options (auto, format)."""

    __tablename__ = "modes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    admin_only: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")


class PostStyle(Base):
    """Post style options (funny, motivation, lifestyle, advice, useful, hack)."""

    __tablename__ = "post_styles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class SocialMediaPlatform(Base):
    """Social media platform options (x/twitter, x/twitter-premium, threads, linkedin, facebook)."""

    __tablename__ = "social_media_platforms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
