from sheetfeeder.engines.base import Engine, PoliteFetcher
from sheetfeeder.engines.static import StaticEngine

__all__ = ["Engine", "PoliteFetcher", "StaticEngine", "get_engine"]


def get_engine(engine_name: str, source):
    if engine_name == "static":
        return StaticEngine(source)
    if engine_name == "playwright":
        from sheetfeeder.engines.playwright_engine import PlaywrightEngine

        return PlaywrightEngine(source)
    raise ValueError(f"Unknown engine: {engine_name}")
