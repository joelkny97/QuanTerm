"""Public research workflow used by the CLI and thin service adapters."""

from .workflow import ResearchConfig, research_backtest

__all__ = ["ResearchConfig", "research_backtest"]

from .paper import PaperConfig, paper_backtest

__all__ += ["PaperConfig", "paper_backtest"]
